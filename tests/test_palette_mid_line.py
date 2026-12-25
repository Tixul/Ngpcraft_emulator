"""The palette is read while the dots come OUT, one line behind the line being composed.

ROM sonde_mi_ligne photographed on an NGPC on 2026-12-25: a register is written in the
middle of a line, a little later on every line. The backdrop colour (0x83E0) and a plane
colour (0x830A) draw a DIAGONAL; scroll, plane priority and window do not. The cut line is
the one BEFORE the line being composed: 2 clocks per dot, first dot about 8 clocks after
the line changes. The same ROM counts 32 `djnz` in one line from RAM: 14 clocks each.
"""

from __future__ import annotations

import unittest

from core import native
from oracle_tools.native_diff import make_rom

CODE, SPARE = 0x5C00, 0x5F00
BACKDROP, WINDOW_WIDTH, OLD, NEW = 0x83E0, 0x8004, 0x000F, 0x0FF0
STORE = b"\xB2\x50"                                            # ld (xde),wa


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class PaletteMidLineTests(unittest.TestCase):

    def _machine(self, code: bytes):
        m = native.NativeMachine(make_rom(b"\x68\xFE"))
        m.set_timing_silicon()
        m.reset(bios_handoff=True)
        self.addCleanup(m.close)
        m.write(0x8000, b"\x00")
        m.write(BACKDROP, OLD.to_bytes(2, "little"))
        m.write(0x8118, b"\x80")
        m.write(CODE, code + b"\x68\xFE")
        m.write(SPARE, b"\x68\xFE")
        cpu = m.cpu()
        cpu.pc, cpu.iff_level = SPARE, 7
        m.set_cpu(cpu)
        return m

    def _write_at(self, clock: int, dest: int, value: int, op: bytes = STORE):
        """Run `op` once line 50 is `clock` clocks old; return (end clock, rows 49 and 50)."""
        m = self._machine(op)
        while m.aux_state().scanline != 50 or m.aux_state().cycle_residue < clock:
            m.run(1, record=False)
        cpu = m.cpu()
        cpu.pc, cpu.regs[2] = CODE, dest
        cpu.regs[0] = value
        m.set_cpu(cpu)
        m.run(1, record=False)
        state = m.aux_state()
        self.assertEqual(state.scanline, 50)
        while m.aux_state().scanline != 53:
            m.run(1, record=False)
        fb = m.framebuffer()
        return state.cycle_residue, fb[49 * 160:50 * 160], fb[50 * 160:51 * 160]

    def test_a_colour_cuts_the_line_on_screen_where_the_beam_is(self) -> None:
        for clock in (40, 120, 200, 280):
            with self.subTest(clock=clock):
                end, shown, composed = self._write_at(clock, BACKDROP, NEW)
                cut = (end - 8 + 1) // 2
                self.assertEqual(list(shown), [OLD] * cut + [NEW] * (160 - cut))
                self.assertEqual(set(composed), {NEW})

    def test_a_colour_written_in_the_blanking_cuts_nothing(self) -> None:
        _, shown, composed = self._write_at(340, BACKDROP, NEW)
        self.assertEqual((set(shown), set(composed)), ({OLD}, {NEW}))

    def test_another_colour_changes_nothing(self) -> None:
        _, shown, composed = self._write_at(120, BACKDROP + 2, NEW)
        self.assertEqual((set(shown), set(composed)), ({OLD}, {OLD}))

    def test_the_window_never_cuts_the_line_on_screen(self) -> None:
        _, shown, composed = self._write_at(120, WINDOW_WIDTH, 0x9850)     # 80 dots, 152 lines
        self.assertEqual(set(shown), {OLD})
        self.assertNotEqual(composed[120], OLD)

    def test_djnz_in_ram_is_14_clocks(self) -> None:
        m = self._machine(b"\xD8\x1C\xFD")                                # djnz wa,$
        cpu = m.cpu()
        cpu.pc, cpu.regs[0] = CODE, 200
        m.set_cpu(cpu)
        m.run(10, record=False)
        a = m.aux_state()
        m.run(100, record=False)
        b = m.aux_state()
        clocks = ((b.scanline - a.scanline) % 199) * 515 + b.cycle_residue - a.cycle_residue
        self.assertEqual(clocks, 1400)


if __name__ == "__main__":
    unittest.main()
