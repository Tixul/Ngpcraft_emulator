"""A save state older than the watchdog must not switch the console off.

Until 2026-12-15 the core never wrote WDMOD (0x6E) at the BIOS hand-off, so the states of
that time hold 00 there. Read literally that is an armed watchdog of 2^16 clocks, less than
a frame: ten of fifteen real states died on loading. They get the BIOS value, F0, back.

Their interrupt frames are also the other way round: PC on top, SR above it (INT-601).
"""

from __future__ import annotations

import unittest

from core import native
from oracle_tools.native_diff import make_rom


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class OldStateWatchdogTests(unittest.TestCase):

    def _restored(self, wd_vint: int | None, registers: bytes = b"\x00\x4E"):
        m = native.NativeMachine(make_rom(b"\x68\xFE"))
        self.addCleanup(m.close)
        m.set_timing_silicon()
        m.reset(bios_handoff=True)
        m.write(0x6E, registers)
        aux = m.aux_state()
        if wd_vint is not None:
            aux.wd_vint = wd_vint
        m.set_aux_state(aux)
        return m

    def test_an_old_state_gets_the_bios_period_back(self) -> None:
        m = self._restored(0)
        self.assertEqual(m.read(0x6E, 1), b"\xF0")
        m.run_frames(20)
        self.assertEqual(m.hw_violations(native.HW_WATCHDOG), 0)

    def test_an_old_state_with_the_watchdog_off_keeps_it_off(self) -> None:
        for registers in (b"\x14\xB1", b"\x14\x4E"):      # 4E after B1: still off
            with self.subTest(registers=registers.hex()):
                m = self._restored(0, registers)
                m.run_frames(20)
                self.assertEqual(m.hw_violations(native.HW_WATCHDOG), 0)

    def test_a_state_of_today_is_restored_as_it_is(self) -> None:
        m = self._restored(None)
        self.assertEqual(m.read(0x6E, 1), b"\x00")
        m.run_frames(20)
        self.assertGreater(m.hw_violations(native.HW_WATCHDOG), 0)

    # --- the interrupt frame -------------------------------------------------------

    OLD_FRAME = bytes([0x3E, 0x01, 0x20, 0x00, 0x42, 0x88])     # Fatal Fury, July 2026
    NEW_FRAME = bytes([0x42, 0x88, 0x3E, 0x01, 0x20, 0x00])

    def _in_an_interrupt(self, stack: bytes, wd_vint: int, level: int = 4) -> bytes:
        m = native.NativeMachine(make_rom(b"\x68\xFE"))
        self.addCleanup(m.close)
        m.set_timing_silicon()
        m.reset(bios_handoff=True)
        m.write(0x6E, b"\x00\x4E")
        base = 0x6C00 - len(stack)
        m.write(base, stack)
        cpu = m.cpu()
        cpu.regs[7] = base
        cpu.iff_level = level
        m.set_cpu(cpu)
        aux = m.aux_state()
        aux.wd_vint = wd_vint
        m.set_aux_state(aux)
        return m.read(base, len(stack))

    def test_an_old_interrupt_frame_is_turned_round(self) -> None:
        self.assertEqual(self._in_an_interrupt(self.OLD_FRAME, 0), self.NEW_FRAME)

    def test_registers_saved_by_the_handler_are_stepped_over(self) -> None:
        saved = bytes([0x12, 0x34, 0x56, 0x78])
        self.assertEqual(self._in_an_interrupt(saved + self.OLD_FRAME, 0),
                         saved + self.NEW_FRAME)

    def test_a_return_address_is_not_a_frame(self) -> None:
        # Cool Boarders, inside a BIOS call: 0xFF7001 then 0xEFFB is no PC and SR.
        saved = bytes.fromhex("0170ff00fbef2000000000")
        self.assertEqual(self._in_an_interrupt(saved + self.OLD_FRAME, 0, level=7),
                         saved + self.NEW_FRAME)

    def test_a_frame_of_today_is_left_alone(self) -> None:
        self.assertEqual(self._in_an_interrupt(self.NEW_FRAME, 0x00400000), self.NEW_FRAME)

    def test_nothing_moves_outside_an_interrupt(self) -> None:
        self.assertEqual(self._in_an_interrupt(self.OLD_FRAME, 0, level=0), self.OLD_FRAME)


if __name__ == "__main__":
    unittest.main()
