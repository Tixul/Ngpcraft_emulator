"""LDIR/LDDR take interrupts BETWEEN iterations (CPU-508 / CPU-407).

TLCS-900/H manual p58: "Interrupt requests are sampled at each iteration" of a
repeated block transfer; an accepted interrupt stacks the address of the LDIR itself,
and the transfer goes on after RETI with the BC it had left. The core ran the whole
loop inside one instruction: a timer or H-blank interrupt due during a long copy was
held until the copy ended. The loop now runs in slices (Machine::block_slice); a
resumed slice pays no new fetch, so an uninterrupted copy costs what it always did
(tests/test_hicolor_copier_phase.py still holds).
"""

from __future__ import annotations

import unittest

from core import native

ENTRY = 0x200040
HANDLER = 0x200080
TRUN, TREG0, T01MOD, INTET01 = 0x20, 0x22, 0x24, 0x73
INTT0 = 16


def _rom() -> bytes:
    rom = bytearray(b"\xFF" * 0x100000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = ENTRY.to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40:0x44] = b"\x83\x11\x68\xFE"      # ldir (XDE),(XHL) ; jr $
    rom[0x80:0x82] = b"\x68\xFE"              # the handler: jr $
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class LdirInterruptibleTests(unittest.TestCase):
    def test_a_timer_interrupt_is_taken_in_the_middle_of_a_long_ldir(self) -> None:
        m = native.NativeMachine(_rom())
        try:
            m.reset(bios_handoff=True)
            m.write(0xFFFF00 + 4 * INTT0, HANDLER.to_bytes(4, "little"))
            m.bus_write(TRUN, 0x00)
            m.bus_write(INTET01, 0x04)            # INTT0 at level 4, nothing pending
            m.bus_write(TREG0, 10)
            m.bus_write(T01MOD, 0x01)             # timer 0 on phiT1
            cpu = m.cpu()
            cpu.pc = ENTRY
            cpu.iff_level = 0
            cpu.regs[3] = 0x4000                  # XHL: source
            cpu.regs[2] = 0x5000                  # XDE: destination
            cpu.regs[1] = 0x1000                  # BC: 4096 bytes, ~57 000 cycles
            m.set_cpu(cpu)
            m.bus_write(TRUN, 0x81)               # go: INTT0 due after ~1 300 cycles
            summary, _ = m.run(1, record=False)   # the LDIR (or what interrupts it)
            cpu = m.cpu()
            self.assertGreaterEqual(summary.irq_deliveries, 1, "no interrupt at all")
            self.assertEqual(cpu.pc, HANDLER)
            bc = cpu.regs[1] & 0xFFFF
            self.assertTrue(0 < bc < 0x1000, f"BC = {bc:#x}: the copy was not interrupted")
            stacked = int.from_bytes(m.read((cpu.regs[7] + 2) & 0xFFFFFF, 4), "little")
            self.assertEqual(stacked & 0xFFFFFF, ENTRY, "the frame must hold the LDIR itself")
            self.assertEqual(cpu.regs[3] - 0x4000, 0x1000 - bc, "XHL walked BC iterations")
        finally:
            m.close()

    def test_an_uninterrupted_ldir_still_counts_as_one_instruction(self) -> None:
        m = native.NativeMachine(_rom())
        try:
            m.reset(bios_handoff=True)                # IFF = 7: nothing interrupts
            cpu = m.cpu()
            cpu.pc = ENTRY
            cpu.regs[3], cpu.regs[2], cpu.regs[1] = 0x4000, 0x5000, 0x100
            m.set_cpu(cpu)
            summary, _ = m.run(1, record=False)
            cpu = m.cpu()
            self.assertEqual(cpu.pc, ENTRY + 2, "run(1) ends after the whole LDIR")
            self.assertEqual(cpu.regs[1] & 0xFFFF, 0)
            self.assertEqual(summary.executed, 1)
        finally:
            m.close()


if __name__ == "__main__":
    unittest.main()
