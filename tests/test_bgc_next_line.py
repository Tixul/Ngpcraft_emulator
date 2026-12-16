"""0x8118 (BGC) takes effect on the NEXT line -- like the scroll, unlike the window.

K2GE Tech Ref p21 (K2GE-208): "The value set in this register is reflected from the next
line on screen." The core read it LIVE when composing a line, so a write during line N
already coloured line N. It is now latched with the 0x8000..0x803F block as each line
opens (Machine::bgc_log). Same harness as tests/test_window_is_live.py: a spinning CPU,
the beam driven to a chosen line through the RASV register, one host write.
"""

from __future__ import annotations

import unittest

from core import native

RASV = 0x8009
BGC = 0x8118
BG_PALETTE = 0x83E0
W, H = 160, 152


def _rom() -> bytes:
    rom = bytearray(b"\xFF" * 0x100000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40:0x43] = b"\x00\x68\xFD"          # nop ; jr -2 (a spin, not a halt)
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class BgcNextLineTests(unittest.TestCase):
    TARGET = 100

    def setUp(self) -> None:
        self.m = native.NativeMachine(_rom())
        self.m.reset(bios_handoff=True)
        self.m.write(0xA000, bytes(32))                               # tile 0: transparent
        self.m.write(0x9000, bytes(0x1000))                           # both planes: tile 0
        self.m.write(BG_PALETTE, bytes([0x0F, 0x00, 0xF0, 0x00]))    # index 0 red, 1 green
        self.m.write(BGC, bytes([0x80]))
        self.m.run_frames(2)

    def tearDown(self) -> None:
        self.m.close()

    def _run_to_line(self, line: int) -> None:
        for _ in range(4000):
            # RAS.V reads one ahead of the line on screen (INT-454).
            if self.m.read(RASV, 1)[0] == (line + 1) % 199:
                return
            self.m.run(32, record=False)
        self.fail(f"the raster never reached line {line}")

    def test_a_write_during_a_line_colours_the_next_one(self) -> None:
        fb = self.m.framebuffer()
        old = fb[self.TARGET * W]
        self.assertEqual(set(fb[self.TARGET * W:(self.TARGET + 1) * W]), {old})
        self._run_to_line(self.TARGET)
        self.m.write(BGC, bytes([0x81]))
        self._run_to_line(151)
        fb = self.m.framebuffer()
        row = lambda y: set(fb[y * W:(y + 1) * W])
        self.assertEqual(row(self.TARGET), {old},
                         "the line the write happened on keeps the old backdrop")
        new = row(self.TARGET + 1)
        self.assertEqual(len(new), 1)
        self.assertNotEqual(new, {old}, "the next line takes the new backdrop")
        self.assertEqual(row(self.TARGET - 1), {old})


if __name__ == "__main__":
    unittest.main()
