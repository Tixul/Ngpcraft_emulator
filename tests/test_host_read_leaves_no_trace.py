"""A HOST read of memory is not a read by the game.

`NativeMachine.read()` goes through the CPU's own `read8`, which also feeds the
RAM-hygiene check ("work RAM read before it was ever written"), the read log and the
per-instruction bus-wait accumulators. Found 2026-12-11 on a homebrew bench: a clean
boot plus two `m.read()` before frame 1 gave two "uninitialised reads by _main" -- the
game had read nothing, a Python tool had.

The counter-test matters as much: a ROM that really reads RAM it never wrote must
still be caught, at its own PC.
"""

from __future__ import annotations

import pytest

from core import native

pytestmark = pytest.mark.skipif(not native.available(), reason="native core not built")

ENTRY = 0x200040
PROBE = 0x4100          # user RAM, never written by either ROM


def _rom(code: bytes) -> bytes:
    rom = bytearray(b"\xFF" * 0x80000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = ENTRY.to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40:0x40 + len(code)] = code
    return bytes(rom)


IDLE = _rom(b"\x00\x68\xFE")                                     # nop ; jr $
READS = _rom(b"\xC1" + PROBE.to_bytes(2, "little") + b"\x21"     # ld a,(0x4100)
             + b"\x68\xFE")                                      # jr $


def _boot(rom: bytes):
    m = native.NativeMachine(rom)
    m.reset(bios_handoff=True)
    m.set_hygiene(True)
    return m


def test_host_reads_are_not_uninitialised_reads():
    m = _boot(IDLE)
    try:
        m.read(PROBE, 2)                       # the bench's two reads, before frame 1
        m.read(0x4000, 0x2C00)                 # and the whole user RAM, for good measure
        m.run_frames(3)
        assert m.uninit_reads() == 0, [(hex(r.pc), hex(r.addr)) for r in m.uninit_read_samples()]
    finally:
        m.close()


def test_a_real_uninitialised_read_is_still_caught_at_the_games_pc():
    m = _boot(READS)
    try:
        m.read(PROBE, 1)                       # a host look first: must not mask it either
        m.run_frames(2)
        samples = m.uninit_read_samples()
        assert m.uninit_reads() >= 1
        assert any(r.addr == PROBE and r.pc == ENTRY for r in samples), \
            [(hex(r.pc), hex(r.addr)) for r in samples]
    finally:
        m.close()


def test_host_reads_do_not_enter_the_read_log():
    m = _boot(IDLE)
    try:
        m.set_read_log(0x4000, 0x6BFF)
        m.read(0x4000, 0x100)
        assert m.read_log_count() == 0
    finally:
        m.close()


def test_host_reads_of_the_cartridge_do_not_change_timing():
    """A wait charged by a host read would be paid by the next guest instruction."""
    a, b = _boot(IDLE), _boot(IDLE)
    try:
        for m in (a, b):
            m.set_cart_wait(3)
            m.run_frames(1)
        for _ in range(50):
            b.read(ENTRY, 4)                   # the debugger peeking at the code at PC
            b.read(0x200000, 64)
            a.run_frames(1)
            b.run_frames(1)
        assert a.cpu().pc == b.cpu().pc
        assert a.aux_state().scanline == b.aux_state().scanline
        assert bytes(a.aux_state()) == bytes(b.aux_state())
    finally:
        a.close()
        b.close()
