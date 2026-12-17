"""The T6W28 attenuates 2 dB per step, and a savestate keeps the STEP (SND-006).

SNK's sound technical manual: each of the 15 attenuation steps is -2 dB, 15 = off.
The old table (base 64, x1.26 per step, rounded DOWN) only held that at the top:
-22 / -30 / -36 dB at steps 10 / 13 / 14. The new one is 256 * 10^(-i/10).

Savestates used to store the AMPLITUDE, which means nothing once the table changes:
an old state would have replayed every held note at the wrong level until the game
wrote that volume again. They now store the step (aux state version 2), and a
version-1 blob is converted back from the old table instead of being refused.
"""

from __future__ import annotations

import math
import unittest

from core import native

# DI ; LD A,0x97 ; LD (0x4001),A ; LD A,0xBC ; LD (0x4000),A ; JR $
#   0x97 = latch tone 0, volume, step 7  -> LEFT  (0x4001)
#   0xBC = latch tone 1, volume, step 12 -> RIGHT (0x4000)
DRIVER = bytes([0xF3, 0x3E, 0x97, 0x32, 0x01, 0x40, 0x3E, 0xBC, 0x32, 0x00, 0x40, 0x18, 0xFE])
OLD_TABLE = (64, 50, 39, 31, 24, 19, 15, 12, 9, 7, 5, 4, 3, 2, 1, 0)


def _rom() -> bytes:
    rom = bytearray(b"\xFF" * 0x80000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x40] = 0x05                                   # HALT
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built")
class ApuVolumeStepTests(unittest.TestCase):
    def setUp(self) -> None:
        self.m = native.NativeMachine(_rom())
        self.m.reset(bios_handoff=True)
        self.m.write(0x7000, DRIVER)
        self.m.write(0x00B8, b"\x55\x55")             # chip and sound CPU running
        self.m.run_frames(2)

    def tearDown(self) -> None:
        self.m.close()

    def test_the_driver_reached_the_chip(self) -> None:
        st = self.m.apu_state()
        self.assertEqual(st.square_vol_left[0], 51, "step 7 = 256 * 10^-0.7")
        self.assertEqual(st.square_vol_right[1], 16, "step 12 = 256 * 10^-1.2")

    def test_two_db_per_step(self) -> None:
        a = self.m.aux_state()
        for step in range(15):
            a.square_vol_left[2] = step
            self.assertTrue(self.m.set_aux_state(a))
            amp = self.m.apu_state().square_vol_left[2]
            db = 20 * math.log10(amp / 256)
            self.assertAlmostEqual(db, -2.0 * step, delta=0.2, msg=f"step {step}: {db:.2f} dB")
        a.square_vol_left[2] = 15
        self.assertTrue(self.m.set_aux_state(a))
        self.assertEqual(self.m.apu_state().square_vol_left[2], 0, "15 = off")

    def test_the_savestate_keeps_the_step(self) -> None:
        a = self.m.aux_state()
        self.assertEqual(a.version, 2)
        self.assertEqual(a.square_vol_left[0], 7)
        self.assertEqual(a.square_vol_right[1], 12)
        self.assertEqual(a.noise_vol_left, 15, "never written: silent")

    def test_a_version_1_state_is_converted_not_refused(self) -> None:
        """Version 1 stored the amplitude on the old table: 12 was step 7, 3 step 12."""
        a = self.m.aux_state()
        a.version = 1
        for i in range(3):
            a.square_vol_left[i] = a.square_vol_right[i] = 0
        a.square_vol_left[0], a.square_vol_right[1], a.noise_vol_left = OLD_TABLE[7], OLD_TABLE[12], 64
        self.assertTrue(self.m.set_aux_state(a), "an old savestate must still load")
        st = self.m.apu_state()
        self.assertEqual((st.square_vol_left[0], st.square_vol_right[1], st.noise_vol_left), (51, 16, 256))
        b = self.m.aux_state()
        self.assertEqual((b.square_vol_left[0], b.square_vol_right[1], b.noise_vol_left), (7, 12, 0))
        self.assertEqual(b.square_vol_left[1], 15, "old amplitude 0 = step 15")


def _busy_rom() -> bytes:
    """DI ; JR $ -- the main CPU spins, so run(n) advances time a few cycles at a time."""
    rom = bytearray(_rom())
    rom[0x40:0x44] = bytes([0x06, 0x07, 0x68, 0xFE])
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built")
class ApuPeriodAtTheEdgeTests(unittest.TestCase):
    """SND-008: a tone period written mid-wave takes effect at the NEXT toggle. The
    chip's divider finishes the half-wave under way on the old value, then reloads.
    The core used to compare the running count with the NEW period at once."""

    def test_the_half_wave_under_way_ends_on_the_old_period(self) -> None:
        m = native.NativeMachine(_busy_rom())
        try:
            m.reset(bios_handoff=True)
            m.write(0x7000, DRIVER)
            m.write(0x00B8, b"\x55\x55")
            m.run(20000, record=False)
            # Half-wave of 0x1000 clocks just started; the register already says 0x200.
            a = m.aux_state()
            a.square_period[0], a.square_counter[0], a.square_vol_left[0] = 0x200, 0, 0
            a.square_phase[0] = 0x1000 << 1
            self.assertTrue(m.set_aux_state(a))
            clocks, last, edges = 0, 0, []
            while len(edges) < 3 and clocks < 20000:
                s, _ = m.run(4, record=False)
                clocks += s.total_cycles // 2          # chip clock = main clock / 2
                ph = m.aux_state().square_phase[0] & 1
                if ph != last:
                    edges.append(clocks)
                    last = ph
            self.assertEqual(len(edges), 3, f"edges: {edges}")
            self.assertAlmostEqual(edges[0], 0x1000, delta=150, msg="old period finishes")
            self.assertAlmostEqual(edges[1] - edges[0], 0x200, delta=150, msg="then the new one")
            self.assertAlmostEqual(edges[2] - edges[1], 0x200, delta=150)
        finally:
            m.close()


if __name__ == "__main__":
    unittest.main()
