"""Reading the high byte of an A/D result clears EOCF and the INTAD request (ADC-007).

Toshiba TMP95C061 p171-173: reading ADREG04H/15H/26H/37H (61H/63H/65H/67H) clears
ADMOD<EOCF> and INTE0AD<IADC>; p33 (INT-033): the INTAD request is NOT cleared by an
instruction writing IxxC -- only by reset or by that read. The core left EOCF at 1 for
ever after the first conversion. A HOST read (debugger, rewind) must clear nothing.
"""

from __future__ import annotations

import unittest

from core import native

ADMOD = 0x6D
EOCF = 0x80
INTE0AD = 0x70            # high nibble: INTAD level, bit 7: its request flip-flop
INTAD = 28                # vector index


def _rom(code: bytes) -> bytes:
    rom = bytearray(b"\xFF" * 0x100000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40:0x40 + len(code)] = code
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class AdcResultReadTests(unittest.TestCase):
    def _converted(self, code: bytes) -> native.NativeMachine:
        m = native.NativeMachine(_rom(code))
        m.reset(bios_handoff=True)                 # interrupts masked: INTAD stays pending
        m.bus_write(ADMOD, 0x04)                   # ADS: start one conversion
        m.run(400, record=False)                   # ...long enough for it to end
        return m

    def test_a_cpu_read_of_the_high_byte_clears_EOCF_and_INTAD(self) -> None:
        m = self._converted(b"\x68\xFE")           # spin: nothing reads the result yet
        try:
            self.assertTrue(m.read(ADMOD, 1)[0] & EOCF, "the conversion did not end")
            self.assertTrue(m.read(INTE0AD, 1)[0] & 0x80, "INTAD not pending")
            # a host read changed nothing
            m.read(0x60, 8)
            self.assertTrue(m.read(ADMOD, 1)[0] & EOCF, "a host read cleared EOCF")
            self.assertTrue(m.read(INTE0AD, 1)[0] & 0x80, "a host read cleared INTAD")
            # the CPU reads 61H
            m.write(0x200100, b"\xC0\x61\x21\x68\xFE")       # ld a,(61H) ; jr $
            cpu = m.cpu(); cpu.pc = 0x200100; m.set_cpu(cpu)
            m.run(3, record=False)
            self.assertFalse(m.read(ADMOD, 1)[0] & EOCF, "EOCF survived the read")
            self.assertFalse(m.read(INTE0AD, 1)[0] & 0x80, "INTAD survived the read")
        finally:
            m.close()

    def test_writing_0_to_the_clear_bit_does_not_clear_INTAD(self) -> None:
        m = self._converted(b"\x68\xFE")
        try:
            m.bus_write(INTE0AD, 0x00)              # IADC = 0: an instruction -- no effect
            self.assertTrue(m.read(INTE0AD, 1)[0] & 0x80, "INT-033: not by an instruction")
        finally:
            m.close()

    def test_ADS_during_a_conversion_restarts_it_without_INTAD(self) -> None:
        # ADC-004 (Toshiba p171): "When ADMOD<ADS> is written 1 during A/D conversion,
        # the conversion is finished halfway and new A/D conversion is started."
        m = native.NativeMachine(_rom(b"\x68\xFE"))
        try:
            m.reset(bios_handoff=True)
            m.bus_write(0x70, 0x00)                    # no INTAD pending to start with
            m.bus_write(ADMOD, 0x04)                   # start: 320 cycles at high speed
            m.run(40, record=False)                    # ~200 cycles in
            self.assertTrue(m.read(ADMOD, 1)[0] & 0x40, "not busy half way")
            m.bus_write(ADMOD, 0x04)                   # ADS again, mid-conversion
            m.run(40, record=False)                    # ~400 cycles after the first start
            self.assertFalse(m.read(ADMOD, 1)[0] & EOCF, "the first conversion finished")
            self.assertFalse(m.read(INTE0AD, 1)[0] & 0x80, "the abandoned one raised INTAD")
            m.run(60, record=False)                    # past 320 after the restart
            self.assertTrue(m.read(ADMOD, 1)[0] & EOCF, "the new conversion never ended")
        finally:
            m.close()


if __name__ == "__main__":
    unittest.main()
