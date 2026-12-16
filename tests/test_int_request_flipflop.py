"""The interrupt request flip-flop is visible and clearable through 70H-7AH (INT-020).

Toshiba TMP95C061 p28-30, Figure 3.3.3 (1): bit 3 / bit 7 of each priority register
(IxxC) is the request flip-flop of the channel whose level sits in that nibble.
Reading it gives 1 while a request is pending; writing 0 clears the request; writing 1
does nothing. The core kept the requests in a private bitmask and 70H-7AH were plain
bytes: a pending request could not be seen there nor purged by the program.
"""

from __future__ import annotations

import unittest

from core import native

INTE45 = 0x71          # low nibble INT4 == VBlank (vector index 11), high nibble INT5 (12)
VBLANK = 11
INT5 = 12


def _rom() -> bytes:
    rom = bytearray(b"\xFF" * 0x100000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40:0x43] = b"\x00\x68\xFD"          # nop ; jr -2
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class RequestFlipFlopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.m = native.NativeMachine(_rom())
        self.m.reset(bios_handoff=True)          # interrupts masked: nothing is accepted

    def tearDown(self) -> None:
        self.m.close()

    def _inte45(self) -> int:
        return self.m.read(INTE45, 1)[0]

    def test_reading_the_clear_bit_shows_a_pending_request(self) -> None:
        self.m.bus_write(INTE45, 0x32)
        self.assertEqual(self._inte45() & 0x88, 0, "nothing pending yet")
        self.m.raise_irq(VBLANK)
        self.assertEqual(self._inte45() & 0x88, 0x08, "INT4 pending -> bit 3")
        self.m.raise_irq(INT5)
        self.assertEqual(self._inte45() & 0x88, 0x88, "INT5 pending -> bit 7")
        self.assertEqual(self._inte45() & 0x77, 0x32, "the levels read back as written")

    def test_writing_0_clears_the_request_and_writing_1_does_not(self) -> None:
        self.m.raise_irq(VBLANK)
        self.m.raise_irq(INT5)
        self.m.bus_write(INTE45, 0x3A)           # bit 3 = 1: INT4 kept; bit 7 = 0: INT5 cleared
        self.assertEqual(self._inte45() & 0x88, 0x08)
        self.m.bus_write(INTE45, 0x32)           # bit 3 = 0: INT4 cleared
        self.assertEqual(self._inte45() & 0x88, 0x00)
        self.m.bus_write(INTE45, 0xBA)           # writing 1 does not RAISE a request
        self.assertEqual(self._inte45() & 0x88, 0x00)

    def test_reading_SC0BUF_clears_INTRX0_and_writing_0_does_not(self) -> None:
        # INT-033 / INT-651 (Toshiba p33): INTRX0 (INTES0 = 77H, low nibble) is cleared
        # by reading the receive buffer -- and not by an instruction writing IxxC.
        m = self.m
        m.serial_set_enabled(True)
        m.bus_write(0xB2, 0x00)                  # our RTS low: ready to receive
        m.serial_write_rx(b"\x5A")
        for _ in range(400):
            m.run(16, record=False)
            if m.read(0x77, 1)[0] & 0x08:
                break
        self.assertTrue(m.read(0x77, 1)[0] & 0x08, "INTRX0 never became pending")
        m.bus_write(0x77, 0x00)                  # IxxC = 0: not for INTRX0
        self.assertTrue(m.read(0x77, 1)[0] & 0x08, "writing 0 cleared INTRX0")
        m.write(0x200100, b"\xC0\x50\x21\x68\xFE")   # ld a,(50H) ; jr $
        cpu = m.cpu(); cpu.pc = 0x200100; m.set_cpu(cpu)
        m.run(3, record=False)
        self.assertFalse(m.read(0x77, 1)[0] & 0x08, "reading SC0BUF left INTRX0 pending")


if __name__ == "__main__":
    unittest.main()
