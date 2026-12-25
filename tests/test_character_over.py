"""CHARACTER OVER and the price of video-RAM accesses, as a console measured them.

Four ROMs photographed on an NGPC on 2026-12-24/25 (ngpc_rnd_limits: character_over,
vitesse_acces, vitesse_acces_2 and vitesse_acces_3). While a line is displayed the K2GE prepares the sprites of the next one in
the same video RAM the program uses; every CPU access there steals time from it:

  19 word accesses in a line   nothing lost
  20 / 21 / 31                 the last 1 / 2 / 12 sprites of the list are missing
  a 32-bit access              counts for two
  palettes, registers          never count
  0x8010 bit 7 (C.OVR)         rises at 19 accesses, cleared at the end of VBlank
"""

from __future__ import annotations

import unittest

from core import native
from oracle_tools.native_diff import make_rom

LINE = 515
OAM, TILE, PALETTE, SCROLL, RAM = 0x88FC, 0xB900, 0x8278, 0x8032, 0x5700
W, B, L, R = b"\xB2\x50", b"\xB2\x41", b"\xB2\x60", b"\x92\x20"     # (XDE) <- WA / A / XWA ; WA <- (XDE)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class CharacterOverTests(unittest.TestCase):

    def _machine(self, op: bytes, count: int, dest: int, line: int = 50):
        """Stopped at the start of raster `line`, ready to run `count` x `op` then `jr $`."""
        m = native.NativeMachine(make_rom(b"\x68\xFE"))
        m.set_timing_silicon()
        m.reset(bios_handoff=True)
        self.addCleanup(m.close)
        m.write(0x8000, b"\x00")                                  # no Vint, no Hint
        m.write(0xA010, b"\xFF" * 16)                             # tile 1: solid
        m.write(0x8206, b"\x0F\x00")                                # red on a white backdrop
        for i in range(64):                                       # 64 columns, on every line
            m.write(0x8800 + i * 4, bytes([1, 0x18, 8 + i * 2, line]))
        m.write(0x5C00, op * count + b"\x68\xFE")
        cpu = m.cpu()
        cpu.pc, cpu.iff_level = 0x5C00 + len(op) * count, 7
        cpu.regs[2], cpu.regs[7] = dest, 0x6A00
        m.set_cpu(cpu)
        while m.aux_state().scanline != line:
            m.run(1, record=False)
        return m

    def _go(self, m) -> None:
        cpu = m.cpu()
        cpu.pc = 0x5C00
        m.set_cpu(cpu)

    def _lost(self, op: bytes, count: int, dest: int) -> tuple[int, bool]:
        """(sprites missing on the next line, C.OVR)."""
        m = self._machine(op, count, dest)
        self._go(m)
        while m.aux_state().scanline == 50:
            m.run(1, record=False)
        flag = bool(m.read(0x8010, 1)[0] & 0x80)
        while m.aux_state().scanline < 53:
            m.run(1, record=False)
        row = m.framebuffer()[51 * 160 : 52 * 160]
        backdrop = row[159]
        # Sprite i covers x = 8+2i .. 15+2i: the rightmost lit pixel names the last one drawn.
        last = max((x for x in range(160) if row[x] != backdrop), default=-1)
        return 64 - ((last - 15) // 2 + 1), flag

    def test_the_staircase_of_the_console(self) -> None:
        for count, lost in ((0, 0), (17, 0), (19, 0), (20, 1), (21, 2), (31, 12)):
            for op in (W, B, R):
                with self.subTest(count=count, op=op.hex()):
                    self.assertEqual(self._lost(op, count, TILE)[0], lost)

    def test_a_long_access_counts_twice(self) -> None:
        for count, lost in ((9, 0), (10, 1), (11, 3), (18, 17)):
            with self.subTest(count=count):
                self.assertEqual(self._lost(L, count, TILE)[0], lost)

    def test_the_flag_rises_at_19(self) -> None:
        # vitesse_acces_2: 19 raised it in 8 phases out of 8 at every start in the line.
        self.assertEqual(self._lost(R, 18, OAM), (0, False))
        self.assertEqual(self._lost(R, 19, OAM), (0, True))
        self.assertEqual(self._lost(L, 9, TILE), (0, False))
        self.assertEqual(self._lost(L, 10, TILE), (1, True))

    def test_palettes_registers_and_work_ram_steal_nothing(self) -> None:
        for dest in (PALETTE, SCROLL, RAM):
            with self.subTest(dest=hex(dest)):
                self.assertEqual(self._lost(B, 30, dest), (0, False))

    def test_vblank_is_free_and_clears_the_flag(self) -> None:
        m = self._machine(W, 40, TILE, line=150)
        self._go(m)
        while m.aux_state().scanline < 155:
            m.run(1, record=False)
        self.assertEqual(m.read(0x8010, 1)[0] & 0xC0, 0xC0, "C.OVR stays readable in VBlank")
        while m.aux_state().scanline != 0:
            m.run(1, record=False)
        self.assertEqual(m.read(0x8010, 1)[0] & 0x80, 0)
        m = self._machine(W, 40, TILE, line=160)
        self._go(m)
        m.run(45, record=False)
        self.assertEqual(m.read(0x8010, 1)[0] & 0x80, 0)

    def test_a_snapshot_taken_mid_line_replays_the_same_machine(self) -> None:
        m = self._machine(W, 31, TILE)
        self._go(m)
        m.run(12, record=False)                                   # 12 accesses already counted
        cpu, aux, image = m.cpu(), m.aux_state(), bytes(m.read(0x4000, 0x8000))

        def finish():
            while m.aux_state().scanline < 53:
                m.run(1, record=False)
            return list(m.framebuffer()[51 * 160 : 52 * 160]), m.aux_state().cycle_residue

        first = finish()
        m.write(0x4000, image)
        m.set_cpu(cpu)
        m.set_aux_state(aux)
        self.assertEqual(finish(), first)

    # --- the clocks -------------------------------------------------------------
    def _clocks(self, op: bytes, dest: int, line: int) -> float:
        """Settled cost of one `op` in a chain, code in RAM."""
        m = self._machine(op, 24, dest, line)
        self._go(m)
        return sum(r.cycles for r in m.run(24)[1][8:]) / 16

    def test_the_price_of_an_access(self) -> None:
        cases = [                         # op, address, clocks while drawing, in VBlank
            (W, RAM, 10, 10), (B, RAM, 10, 10), (R, RAM, 8, 8), (L, RAM, 12, 12),
            (W, PALETTE, 10, 10), (W, SCROLL, 10, 10),
            (W, OAM, 12, 10), (R, OAM, 12, 8), (W, TILE, 12, 10), (R, TILE, 12, 8),
        ]
        for op, dest, drawing, blank in cases:
            with self.subTest(op=op.hex(), dest=hex(dest)):
                self.assertEqual(self._clocks(op, dest, 50), drawing)
                self.assertEqual(self._clocks(op, dest, 160), blank)
        # The write is posted: the last one's wait falls on the next instruction, outside
        # the 16 counted here -- a quarter of a clock each.
        self.assertAlmostEqual(self._clocks(L, TILE, 50), 20, delta=0.25)
        self.assertEqual(self._clocks(L, TILE, 160), 12)

    def test_what_code_in_ram_costs(self) -> None:
        # vitesse_acces_2 and _3, console 2026-12-25, clocks of one pattern repeated.
        nop, inc, jr, jrl = b"\x00", b"\xD9\x61", b"\x68\x00", b"\x78\x00\x00"
        add = b"\xD9\xC8\x01\x00"
        cases = [
            ("store, 2 nops", W + nop * 2, 18), ("store, load", W + R, 18),
            ("store, inc", W + inc, 14), ("long store, store", L + W, 20),
            ("sll 1", b"\xD8\xEE\x01" + nop, 12), ("sll 4", b"\xD8\xEE\x04" + nop, 12),
            ("jr to an even address", jr + add + nop * 2, 26),
            ("jr to an odd address", nop + jr + add + nop, 28),
            ("push run", b"\x28" * 8 + b"\x48" * 8, 128),
            ("push, pop", b"\x28\x48" * 2, 28),
            # The access waits for the prefetch already under way: 12 at an even
            # address, 10 at an odd one for a load, the other way round for a store.
            ("load (r+d8), nop", b"\x9A\x02\x20" + nop, 14),
            ("load (r+d8) twice", b"\x9A\x02\x20" * 2, 24),
            ("store (r+d8), nop", b"\xBA\x02\x50" + nop, 14),
            ("store (r+d8) twice", b"\xBA\x02\x50" * 2, 22),
            ("jrl not taken, nop", b"\x70\x00\x00" + nop, 10),
            ("bit 0,(mem)", b"\xB2\xC8", 14), ("set 0,(mem)", b"\xB2\xB8", 16),
        ]
        for name, code, clocks in cases:
            with self.subTest(name):
                m = self._machine(code, 12, RAM, 160)
                self._go(m)
                pcs, total = 0x5C00 + 4 * len(code), 0
                while m.cpu().pc < pcs:
                    m.run(1, record=False)
                while m.cpu().pc < pcs + 4 * len(code):
                    total += m.run(1)[1][0].cycles
                self.assertEqual(total, 4 * clocks)

    def test_a_block_copy_pays_for_a_video_source_only(self) -> None:
        def copy(src: int, dst: int, line: int, op: bytes = b"\x93\x11") -> int:
            m = self._machine(op, 1, dst, line)                    # ldirw (XDE+),(XHL+)
            self._go(m)
            cpu = m.cpu()
            cpu.regs[3], cpu.regs[1] = src, 16
            m.set_cpu(cpu)
            return m.run(1)[0].total_cycles
        base = copy(RAM, RAM + 0x40, 50)
        self.assertEqual(copy(RAM, TILE, 50), base)
        self.assertEqual(copy(TILE, RAM, 160), base)
        # vitesse_acces_2: 14 per word and nothing more from RAM; +2 per word and +2 once
        # when the source is video RAM being displayed. The queue is empty at the start here.
        self.assertEqual(copy(TILE, RAM, 50), base + 16 * 2 + 2)
        # LDIW: 18 clocks in a chain; alone, both pay the same start on an empty queue.
        self.assertEqual(copy(RAM, RAM + 0x40, 50, b"\x93\x10") - 18, 6)


if __name__ == "__main__":
    unittest.main()
