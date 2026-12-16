"""HI.E (0x8000 bit 6) gates the H-INT pulses that clock Timer0 through TI0.

Confirmed on a colour console 2026-12-06 (OPEN_ITEMS): two builds of one ROM
differing ONLY by the byte loaded into 0x8000 -- 0x80 (VI.E=1, HI.E=0) and 0xC0
(both set). The console runs the HBlank-clocked Timer0 multiplexer only with 0xC0;
with 0x80 it shows the eight initial sprites. The core showed all of them in both,
because it produced the pulses without looking at HI.E.

What must hold, in BOTH trees of the core:
  * HI.E=0: no new TI0 pulse, so Timer0 on TI0 does not count;
  * HI.E=1: the 152 pulses per frame, unchanged;
  * VBlank still follows VI.E alone, internal timer clocks are not touched;
  * a pulse produced before the switch is not taken back.
"""

from __future__ import annotations

import pytest

from core import native
from core.frame_timing import (
    CYCLES_PER_SCANLINE,
    SCANLINES_PER_FRAME,
    RasterController,
)

TRUN, TREG0, TREG1, T01MOD = 0x20, 0x22, 0x23, 0x24
K2GE_CONTROL = 0x8000
VBLANK_VECTOR = 11                              # kIrqVectorIndexVBlank

needs_native = pytest.mark.skipif(not native.available(), reason="native core not built")


def _rom() -> bytes:
    rom = bytearray(b"\xFF" * 0x80000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40:0x44] = b"\x00\x68\xFE\x00"      # nop ; jr $ -- touches no register
    return bytes(rom)


def _machine(control: int):
    m = native.NativeMachine(_rom())
    m.reset(bios_handoff=True)
    m.write(TRUN, b"\x00")                      # stop everything while arming
    m.write(T01MOD, bytes([0b0100]))            # T0 <- TI0 (H-INT), T1 <- internal T1
    m.write(TREG0, b"\xFF")                     # never matches within a frame: pure count
    m.write(TREG1, b"\xFF")
    m.write(K2GE_CONTROL, bytes([control]))
    m.write(TRUN, bytes([0x80 | 0x01 | 0x02]))  # prescaler + T0 + T1
    return m


def _count(m, i: int) -> int:
    return int(m.aux_state().timer_count[i])


@needs_native
def test_hie_clear_timer0_on_ti0_does_not_count():
    m = _machine(0x80)
    try:
        m.run_frames(1)
        assert _count(m, 0) == 0
        assert _count(m, 1) > 0, "the internal clock must keep running"
    finally:
        m.close()


@needs_native
def test_hie_set_timer0_counts_the_hblank_pulses():
    m = _machine(0xC0)
    try:
        m.run_frames(1)
        assert _count(m, 0) > 100              # 152 pulses a frame, phase aside
    finally:
        m.close()


@needs_native
def test_vblank_still_follows_vie_with_hie_clear():
    """HI.E gates the H-INT only: with VI.E=1 the VBlank source still fires."""
    seen = {}
    for control in (0x00, 0x80):
        m = _machine(control)
        try:
            s = m.run_frames(1)
            pending = bool(int(m.aux_state().irq_pending) >> VBLANK_VECTOR & 1)
            seen[control] = (int(s.irq_deliveries), pending)
        finally:
            m.close()
    off_deliveries, off_pending = seen[0x00]
    on_deliveries, on_pending = seen[0x80]
    assert not off_pending
    assert on_pending or on_deliveries > off_deliveries, seen


@needs_native
def test_hie_switched_off_mid_frame_stops_the_count_there():
    m = _machine(0xC0)
    try:
        m.run_frames(1)
        counted = _count(m, 0)
        assert counted > 0
        m.write(K2GE_CONTROL, b"\x80")
        m.run_frames(2)
        assert _count(m, 0) == counted
        m.write(K2GE_CONTROL, b"\xC0")         # and back on: counting resumes
        m.run_frames(1)
        # 152 more pulses on an 8-bit counter matching at 0xFF: it moved (and wrapped).
        assert _count(m, 0) == (counted + 152) % 255
    finally:
        m.close()


# --- the Python tree ---------------------------------------------------------

def _pulses_over_a_frame(raster: RasterController, *, hint_enabled: bool) -> int:
    total = 0
    for _ in range(SCANLINES_PER_FRAME):
        raster.tick(CYCLES_PER_SCANLINE, hint_enabled=hint_enabled)
        total += raster.take_hint_pulses()
    return total


def test_python_raster_produces_no_pulse_with_hie_clear():
    assert _pulses_over_a_frame(RasterController(), hint_enabled=False) == 0


def test_python_raster_keeps_152_pulses_with_hie_set():
    assert _pulses_over_a_frame(RasterController(), hint_enabled=True) == 152


def test_python_pulse_made_before_the_switch_stays_pending():
    raster = RasterController()
    raster.tick(CYCLES_PER_SCANLINE, hint_enabled=True)      # enters line 1: a pulse
    raster.tick(CYCLES_PER_SCANLINE, hint_enabled=False)     # line 2: none, but no loss
    assert raster.take_hint_pulses() == 1


def test_python_session_reads_hie_from_the_register():
    from core.run_steps import _hint_enabled

    class _NoBus:                                              # memory overlay wins
        bus = None

    assert _hint_enabled(_NoBus(), {K2GE_CONTROL: 0x80}) is False
    assert _hint_enabled(_NoBus(), {K2GE_CONTROL: 0xC0}) is True
    assert _hint_enabled(None, {}) is True
