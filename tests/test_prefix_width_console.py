"""Registre de conformité, CPU-108 / CPU-109 (source MES-COMPAT, ROM hw_test_off et
hw_test_d0 flashées le 2026-07-03) : la largeur des préfixes registre.

  CPU-108  D8..DF = registre MOT : `D8 89` (ld BC,WA) laisse XBC = AAAA3344 ; `D9 1C`
           (djnz BC) fait passer BC de 0000 à FFFF sans toucher le mot haut (0002FFFF).
  CPU-109  D0..D7 = famille MÉMOIRE mot (pas registre direct) : `D0 B6 3F 50 00` est
           `cpw (0xB6),0050H`, 5 octets.
Ces tests visent le cœur C++ (le cœur Python a les siens dans test_execute.py).
"""

from __future__ import annotations

import unittest
from pathlib import Path

from core import native
from oracle_tools.native_diff import ENTRY, make_rom

HLE_BIOS = Path(__file__).resolve().parents[1] / "hle_bios" / "bios_hle.bin"
XWA, XBC = 0, 1


def _run_one(body: bytes, regs: dict[int, int]):
    m = native.NativeMachine(make_rom(body + b"\x68\xFE"), bios=HLE_BIOS.read_bytes())
    m.reset(bios_handoff=True)
    cpu = m.cpu()
    cpu.pc = ENTRY
    cpu.iff_level = 7
    for k, v in regs.items():
        cpu.regs[k] = v
    m.set_cpu(cpu)
    m.run(1, record=False)
    cpu = m.cpu()
    m.close()
    return cpu


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
@unittest.skipUnless(HLE_BIOS.is_file(), "hle_bios/bios_hle.bin missing")
class PrefixWidthTests(unittest.TestCase):

    def test_D8_prefix_copies_a_word(self) -> None:
        cpu = _run_one(b"\xD8\x89", {XBC: 0xAAAA1111, XWA: 0x55553344})
        self.assertEqual(cpu.regs[XBC], 0xAAAA3344, "console : AAAA3344")

    def test_D9_djnz_decrements_a_word(self) -> None:
        cpu = _run_one(b"\xD9\x1C\x00", {XBC: 0x00020000})   # djnz BC,$+3 (déplacement 0)
        self.assertEqual(cpu.regs[XBC], 0x0002FFFF, "console : 0002FFFF")

    def test_D0_is_a_word_memory_form(self) -> None:
        cpu = _run_one(b"\xD0\xB6\x3F\x50\x00", {})
        self.assertEqual(cpu.pc, ENTRY + 5, "cpw (0xB6),0050H : 5 octets")


if __name__ == "__main__":
    unittest.main()
