"""Chantier BUS (15/12/2026) : le coeur contre les deux ROM console du banc v24.

Voir hw_calibration/v24_gate.py : 14 acces de donnee (BEXCS = 02H), la relecture des
registres de bus en ecriture seule, et 16 instructions (MUL/DIV, C7, CPIR, jp, nop).
Chaque chiffre est celui que la console a affiche ; ce test etait ROUGE sur le modele
« a credit » d'avant (lignes 3/4/5/8/9/A/E du bus, MUL/DIV, C7, relecture).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from core import native

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hw_calibration"))
import v24_gate as G  # noqa: E402


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
@unittest.skipUnless((ROOT / "bios.bin").is_file(), "bios.bin missing")
class BusSiliconV24Tests(unittest.TestCase):

    def test_each_data_access_costs_what_the_console_measured(self) -> None:
        costs, _ = G.read_bus()
        for t, (lab, si) in G.BUS_SILICON.items():
            with self.subTest(test=t, acces=lab):
                self.assertLess(abs(costs[t] - si), G.TOL, f"{lab} : coeur {costs[t]:.2f}, console {si}")

    def test_write_only_bus_registers_read_back_ff(self) -> None:
        _, rb = G.read_bus()
        self.assertEqual(rb.hex(" "), G.READBACK_SILICON.hex(" "))

    def test_each_instruction_costs_what_the_console_measured(self) -> None:
        for (lab, si), c in zip(G.CONF_SILICON, G.read_conf()):
            with self.subTest(instruction=lab):
                self.assertLess(abs(c - si), G.TOL, f"{lab} : coeur {c:.2f}, console {si}")


if __name__ == "__main__":
    unittest.main()
