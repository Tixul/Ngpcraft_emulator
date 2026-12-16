"""T01M = 01: timers 0 and 1 make ONE 16-bit interval timer (TMR8-202).

Toshiba TMP95C061 p92-101 (its example, Table 3.8 (2): F4H:24H = 62 500 clocks):
the period is TREG1 x 256 + TREG0, with INTT1 at each match and no INTT0 at all. The
core cascaded the 8-bit MATCHES instead: INTT1 every TREG0 x TREG1 clocks, plus INTT0s.
Here 02H:24H = 548 clocks (the cascade gave 72) -- Toshiba's own pair would take
8 M cycles at phiT1 and the hand-off watchdog bites first. The request flip-flops
are read in INTET01 (73H) bit 3 (INTT0) and bit 7 (INTT1) -- INT-020.
"""

from __future__ import annotations

import unittest

from core import native

TRUN, TREG0, TREG1, T01MOD, INTET01 = 0x20, 0x22, 0x23, 0x24, 0x73


def _rom() -> bytes:
    rom = bytearray(b"\xFF" * 0x100000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40:0x42] = b"\x68\xFE"              # jr $
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class Timer16BitTests(unittest.TestCase):
    def _cycles_to_first(self, t01mod: int, treg0: int, treg1: int, bit: int) -> tuple[int, int]:
        """Cycles until the INTET01 request `bit` appears, and the other bit then."""
        m = native.NativeMachine(_rom())
        try:
            m.reset(bios_handoff=True)                      # interrupts masked
            m.bus_write(TRUN, 0x00)
            m.bus_write(INTET01, 0x00)                      # no request pending
            m.bus_write(TREG0, treg0)
            m.bus_write(TREG1, treg1)
            m.bus_write(T01MOD, t01mod)
            m.bus_write(TRUN, 0x83)                         # prescaler + timers 0, 1
            total = 0
            for _ in range(200_000):
                summary, _ = m.run(20, record=False)
                total += summary.total_cycles
                flags = m.read(INTET01, 1)[0]
                if flags & bit:
                    return total, flags & (0x88 ^ bit)
            self.fail("the request never came")
        finally:
            m.close()

    def test_the_pair_counts_TREG1_x_256_plus_TREG0(self) -> None:
        # 8-bit reference: timer 0 alone, phiT1, TREG0 = 100 -> 100 clocks to INTT0.
        ref, _ = self._cycles_to_first(0x01, 100, 0, 0x08)
        # 16-bit, phiT1 on timer 0: 0224H = 548 clocks to INTT1.
        got, intt0 = self._cycles_to_first(0x41, 0x24, 0x02, 0x80)
        self.assertAlmostEqual(got / ref, 5.48, delta=5.48 * 0.02,
                               msg=f"{got} cycles against {ref} for 100 clocks")
        self.assertEqual(intt0, 0, "a 16-bit pair raises no INTT0")


if __name__ == "__main__":
    unittest.main()
