"""The main CPU touching the Z80's RAM stops the Z80, as a console measured it.

ROM hw_test_z80bus, photographed on an NGPC on 2026-12-29 (two passes). Costs are main-CPU
clocks (6.144 MHz) per access:

  Z80 loses    8 for a byte or an even word, 12 for a long or an odd word, reads and
               writes alike, block copies included
  main waits   for the end of the Z80's machine cycle: +5.3 to +9 per spaced access on
               average, nothing while the Z80 is held in reset
  controls     work RAM and the 0xBC register cost neither CPU anything
  `ldirb`      14 per byte from the cartridge as from RAM (`ldirw`: 18 per word)

Without the Z80's loss the sound driver outran the uploads and Crush Roller switched the
console off (issue 37). The wait must be exact to the machine cycle too: two clocks more or
less per access, and Densetsu no Ogre Battle Gaiden loses its music.
"""

from __future__ import annotations

import unittest

from core import native
from oracle_tools.native_diff import make_rom

N = 64
Z, RAM = 0x7D00, 0x5F00
WB, WW, WL = b"\xB2\x41", b"\xB2\x50", b"\xB2\x60"      # ld (xde),a / wa / xwa
RB, RW, RL = b"\x82\x21", b"\x92\x20", b"\xA2\x20"      # ld a / wa / xwa,(xde)
LDIRB, LDIRW = b"\x83\x11", b"\x93\x11"                 # (xde+) <- (xhl+)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class Z80BusRequestTests(unittest.TestCase):

    def _run(self, code: bytes, dest: int, *, z80: bool = True, src: int = 0x5A00, bc: int = N):
        """(main clocks, clocks the Z80 lost) for `code` run from work RAM."""
        m = native.NativeMachine(make_rom(b"\x68\xFE"))
        self.addCleanup(m.close)
        m.set_timing_silicon()
        m.reset(bios_handoff=True)
        m.write(0x8000, b"\x00")                               # no Vint, no Hint
        m.write(0x7000, b"\x00" * 0x40 + b"\x18\xBE")          # Z80: 64 nop ; jr 0
        end = 0x5C00 + len(code)
        m.write(0x5C00, code + b"\x68\xFE")
        cpu = m.cpu()
        cpu.pc, cpu.iff_level = 0x5C00, 7
        cpu.regs[1], cpu.regs[2], cpu.regs[3], cpu.regs[7] = bc, dest, src, 0x6A00
        m.set_cpu(cpu)
        if z80:
            aux = m.aux_state()
            aux.z80_running, aux.z80_pc, aux.z80_cycle_credit = 1, 0, 0
            m.set_aux_state(aux)
        clocks = 0
        while m.cpu().pc != end:
            clocks += m.run(1, record=False)[0].total_cycles
        return clocks, clocks - self._z80_clocks(m)

    @staticmethod
    def _z80_clocks(m) -> int:
        """Main clocks the Z80 really used: 64 nop (4 T) and a jr (12 T) a turn."""
        aux = m.aux_state()
        turns, rest = divmod(aux.z80_executed, 65)
        return 2 * (turns * (64 * 4 + 12) + rest * 4) + aux.z80_cycle_credit

    def _loss(self, op: bytes, dest: int) -> float:
        return self._run(op * N, dest)[1] / N

    def test_the_z80_loses_8_or_12(self) -> None:
        for op, dest, want in ((WB, Z, 8), (WW, Z, 8), (WL, Z, 12), (WW, Z + 1, 12),
                               (RB, Z, 8), (RW, Z, 8), (RL, Z, 12), (RW, Z + 1, 12)):
            with self.subTest(op=op.hex(), dest=hex(dest)):
                self.assertAlmostEqual(self._loss(op, dest), want, delta=0.3)

    def test_block_copies_cost_the_z80_8_per_access(self) -> None:
        for op, dest, src in ((LDIRB, 0x7800, 0x5A00), (LDIRW, 0x7800, 0x5A00),
                              (LDIRB, 0x6000, 0x7800), (LDIRB, 0x7800, 0x200000)):
            with self.subTest(op=op.hex(), src=hex(src)):
                self.assertAlmostEqual(self._run(op, dest, src=src)[1] / N, 8, delta=0.3)

    def test_the_main_cpu_waits_only_for_a_running_z80(self) -> None:
        for op in (WB, WW, WL, RB, RW, RL):
            with self.subTest(op=op.hex()):
                ram = self._run(op * N, RAM)[0]
                self.assertEqual(self._run(op * N, Z, z80=False)[0], ram)
                wait = (self._run(op * N, Z)[0] - ram) / N
                self.assertGreater(wait, 4)
                self.assertLess(wait, 10)

    def test_the_wait_ends_with_the_machine_cycle(self) -> None:
        """One access, the Z80 `left` clocks before the end of an instruction."""
        plain = self._run(WB, Z, z80=False)[0]

        def wait(prog: bytes, t_states: int, left: int) -> int:
            m = native.NativeMachine(make_rom(b"\x68\xFE"))
            self.addCleanup(m.close)
            m.set_timing_silicon()
            m.reset(bios_handoff=True)
            m.write(0x8000, b"\x00")
            m.write(0x7000, prog)
            m.write(0x5C00, WB + b"\x68\xFE")
            cpu = m.cpu()
            cpu.pc, cpu.iff_level, cpu.regs[2], cpu.regs[7] = 0x5C00, 7, Z, 0x6A00
            m.set_cpu(cpu)
            aux = m.aux_state()
            aux.z80_running, aux.z80_pc, aux.z80_sp = 1, 0, 0x0800
            # The access is asked for 4 clocks before the end of the main instruction.
            aux.z80_cycle_credit = 2 * t_states - left - plain + 4
            m.set_aux_state(aux)
            return m.run(1, record=False)[0].total_cycles - plain

        # jr = 12 T, cycles 4,3,5: the last one is 10 clocks, the one before 6, the first 8.
        jr = b"\x18\xFE"
        for left, want in ((2, 2), (10, 10), (12, 2), (16, 6), (18, 2)):
            with self.subTest(left=left):
                self.assertEqual(wait(jr, 12, left), want + 2)

    def test_work_ram_costs_the_z80_nothing(self) -> None:
        for op in (WB, WL, RB):
            self.assertAlmostEqual(self._loss(op, RAM), 0, delta=0.3)
        self.assertAlmostEqual(self._run(LDIRB, 0x6000)[1] / N, 0, delta=0.3)

    def test_a_byte_copy_from_the_cartridge_costs_what_ram_costs(self) -> None:
        self.assertEqual(self._run(LDIRB, 0x6000, src=0x200000)[0], self._run(LDIRB, 0x6000)[0])
        words = self._run(LDIRW, 0x6000, src=0x200000)[0] - self._run(LDIRW, 0x6000)[0]
        self.assertEqual(words, 4 * N)


if __name__ == "__main__":
    unittest.main()
