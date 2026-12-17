"""Registre de conformité, PORT-101 (source MES-LINK-2P) : le bloc de ports 0xB0-0xBF
a des bits d'ENTRÉE en lecture seule. Une console seule, sans câble, relit B3 = 04,
B6 = 05 et BC = FE (sonde link_port_probe), pas l'octet écrit.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from core import native
from oracle_tools.native_diff import ENTRY, make_rom

HLE_BIOS = Path(__file__).resolve().parents[1] / "hle_bios" / "bios_hle.bin"


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
@unittest.skipUnless(HLE_BIOS.is_file(), "hle_bios/bios_hle.bin missing")
class LinkPortInputTests(unittest.TestCase):

    def test_ports_read_what_the_console_read_without_a_cable(self) -> None:
        with native.NativeMachine(make_rom(b"\x68\xFE"), bios=HLE_BIOS.read_bytes()) as m:
            m.reset(bios_handoff=True)
            cpu = m.cpu()
            cpu.pc = ENTRY
            m.set_cpu(cpu)
            self.assertEqual(m.read(0xB6, 1)[0], 0x05, "B6")
            # BC is the Z80 mailbox: FC at the cart's first instruction (console, 16/12,
            # hw_test_entry_page = the real BIOS emulated); link_port_probe read FE LATER.
            self.assertEqual(m.read(0xBC, 1)[0], 0xFC, "BC")
            m.write(0xB3, bytes([0x00]))
            self.assertEqual(m.read(0xB3, 1)[0], 0x04, "B3 : le bit 2 est une entrée, il relit 1")

    def test_b2_keeps_only_its_rts_bit(self) -> None:
        """PORT-104 (MES-DEVLOG, sonde link_port_probe) : FF écrit en B2 se relit 01."""
        with native.NativeMachine(make_rom(b"\x68\xFE"), bios=HLE_BIOS.read_bytes()) as m:
            m.reset(bios_handoff=True)
            m.write(0xB2, bytes([0xFF]))
            self.assertEqual(m.read(0xB2, 1)[0], 0x01)
            m.write(0xB2, bytes([0xFE]))
            self.assertEqual(m.read(0xB2, 1)[0], 0x00)


if __name__ == "__main__":
    unittest.main()
