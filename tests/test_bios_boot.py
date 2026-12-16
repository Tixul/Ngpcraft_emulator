"""THE CONSOLE POWERING ON — and the coin cell that makes the second boot different.

⛔ WHAT THIS FIXES. `bios_handoff=False` was documented as "run the real BIOS". It did
not: `ngpc_reset` set `PC = the cartridge's entry point` in BOTH branches, so the BIOS's
own boot code had never executed in this emulator, in either mode. We diagnosed exactly
that in pass 237 and never fixed it. Overloading one bool had hidden a third case:

    RAW       PC = cart entry, nothing seeded   (the differential / fuzz mode)
    HANDOFF   PC = cart entry + what the BIOS boot leaves behind   (THE DEFAULT)
    BIOS BOOT PC = the hardware RESET VECTOR, and the real BIOS runs

⚡ AND THE CONSOLE'S RAM IS NOT VOLATILE. A coin cell holds the 12 KiB alive, which is
why the BIOS remembers your language and the date -- and why PULLING THE BATTERIES WIPES
IT (the user hit exactly this on real hardware). `0x6C7A` is the marker the BIOS writes
when it enters or leaves a halt, so it is non-zero once the console has booted once, and
the hardware consults it on power-on:

    RAM blank -> the RESET vector (0xFF204A): a first-ever boot.
    RAM kept  -> VECT_SHUTDOWN (0xFF27A2): resume, so the BIOS can run the cleanup it
                 would normally do when you swap cartridges.

(The rule was derived from SNK's own code; the RAM marker at 0x2c7a is what the
BIOS itself tests.)
"""

from __future__ import annotations

import unittest
from pathlib import Path

from core import native

from rom_paths import BIOS as _BIOS, ROMS as _ROMS
BIOS_PATH = _BIOS

RESET_VECTOR_TARGET = 0xFF204A     # what the retail BIOS's table at 0xFFFF00 points to
SHUTDOWN_VECTOR_TARGET = 0xFF27A2  # ... and its VECT_SHUTDOWN at 0xFFFE00
RAM_MARKER = 0x006C7A
INT0_POWER = 8


def _rom() -> bytes:
    rom = bytearray(b"\xFF" * 0x100000)
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40] = 0x05                    # halt
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built")
@unittest.skipUnless(BIOS_PATH.exists(), "there is no BIOS to boot")
class BiosBootTests(unittest.TestCase):
    def _machine(self, battery: bytes | None = None) -> native.NativeMachine:
        m = native.NativeMachine(_rom(), bios=BIOS_PATH.read_bytes())
        m.set_battery_ram(battery)
        m.reset(real_bios=True)
        return m

    def test_a_cold_console_starts_at_the_HARDWARE_RESET_VECTOR(self) -> None:
        """Not at the cartridge. This is the bug: the BIOS had never run."""
        with self._machine() as m:
            self.assertEqual(m.cpu().pc, RESET_VECTOR_TARGET)

    def test_a_cold_reset_masks_interrupts_and_puts_the_stack_at_100H(self) -> None:
        """CPU-002 (Toshiba TMP95C061 p15/p17/p22): RESET sets XSP = 100H and
        IFF2..0 = 111. The core used to zero the whole CPU: IFF = 0, so every
        maskable interrupt was accepted from the BIOS's first instruction."""
        with self._machine() as m:
            cpu = m.cpu()
            self.assertEqual(cpu.iff_level, 7, "maskable interrupts not refused at reset")
            self.assertEqual(cpu.regs[7], 0x100, "XSP is not 100H after reset")

    def test_the_handoff_still_starts_at_the_CARTRIDGE(self) -> None:
        """The default path is unchanged -- a game is handed a console, not a boot."""
        with native.NativeMachine(_rom(), bios=BIOS_PATH.read_bytes()) as m:
            m.reset(bios_handoff=True)
            self.assertEqual(m.cpu().pc, 0x200040)
            m.reset(bios_handoff=False)     # RAW: still the cart, nothing seeded
            self.assertEqual(m.cpu().pc, 0x200040)
            self.assertEqual(m.cpu().regs[7], 0, "RAW seeded a register")

    def test_the_bios_actually_RUNS_and_its_interrupts_arrive(self) -> None:
        """It boots, sleeps, wakes on POWER -- and then its ISR runs every frame.

        The `halt` is not a hang: it IS the console switched off, waiting for the
        POWER button. ⚠️ The core presses it ITSELF, once, the first time the BIOS
        parks on a HALT in BIOS space (core.cpp, `power_nmi_count`): run_frames no
        longer stops there. This test used to wait for that stop and press POWER
        itself; it stayed red from the day the core took the press over (2026-12-16:
        updated). What it proves is unchanged: the real BIOS runs, arms its
        interrupts, and they arrive.
        """
        with self._machine() as m:
            for _ in range(40):
                s = m.run_frames(1)
                self.assertNotEqual(s.stop_status, native.STATUS_HALTED,
                                    "the BIOS halted for good: POWER was never pressed")

            # It is alive: the K2GE is on and the BIOS has armed its interrupts.
            # Levels only: bits 3 / 7 read the request flip-flops (INT-020).
            self.assertEqual(m.read(0x000071, 1)[0] & 0x77, 0x54, "INTE45 not armed by the BIOS")
            deliveries = sum(m.run_frames(1).irq_deliveries for _ in range(10))
            self.assertGreaterEqual(deliveries, 8, "the BIOS's interrupts are not arriving")

    def test_the_coin_cell_keeps_the_ram_across_a_power_cycle(self) -> None:
        with self._machine() as m:
            for _ in range(40):
                s = m.run_frames(1)
                if s.stop_status == native.STATUS_HALTED:
                    m.raise_irq(INT0_POWER)
            kept = m.battery_ram()
        self.assertNotEqual(kept[RAM_MARKER - native.RAM_START], 0,
                            "the BIOS never wrote its own boot marker")

        with self._machine(kept) as m:
            self.assertEqual(
                m.read(RAM_MARKER, 1), bytes([kept[RAM_MARKER - native.RAM_START]]),
                "reset() wiped the battery-backed RAM -- that is a factory reset, not a power cycle",
            )

    def test_a_console_that_has_booted_before_RESUMES_instead(self) -> None:
        """The marker in the kept RAM sends power-on to VECT_SHUTDOWN, not the reset vector."""
        ram = bytearray(native.RAM_SIZE)
        ram[RAM_MARKER - native.RAM_START] = 0xA5        # "I have been switched on before"
        with self._machine(bytes(ram)) as m:
            self.assertEqual(m.cpu().pc, SHUTDOWN_VECTOR_TARGET)
            self.assertEqual(m.cpu().regs[7], 0x006C00, "a system call needs a stack")

    def test_a_DEAD_cell_is_a_first_ever_boot(self) -> None:
        with self._machine(None) as m:
            self.assertEqual(m.cpu().pc, RESET_VECTOR_TARGET)
        with self._machine(bytes(native.RAM_SIZE)) as m:   # present but blank
            self.assertEqual(m.cpu().pc, RESET_VECTOR_TARGET)


    def test_a_configured_console_plays_its_intro(self) -> None:
        """A console that has booted before RESUMES -- and the intro must still play.

        ⛔ Tixul, 15/12: "l'animation du BIOS ne se lance pas, à la place un écran blanc
        de quelques secondes" -- and RESET in game brought it back. The resume path does
        `A = (6E) & F2h | 14h -> (6E)` at 0xFF10C2: it KEEPS the watchdog enable bit. Our
        power-on handed it the Toshiba reset value 0x80 (enabled), so WDMOD came out 0x94,
        and the wait-for-VBlank at 0xFF112F (two frames, no refresh) was bitten every
        time: INTWD, back to 0xFF1074, forever. On hardware the power-off routine at
        0xFF1830 (`ld (6E),14h`) disarmed it before the CPU stopped -- a resume is not
        a reset.
        """
        ram = bytearray(native.RAM_SIZE)
        ram[RAM_MARKER - native.RAM_START] = 0xA5
        ram[RAM_MARKER + 1 - native.RAM_START] = 0xA5
        with self._machine(bytes(ram)) as m:
            self.assertEqual(m.read(0x00006E, 1), b"\x14", "the watchdog is armed on a resume")
            pressed = False
            drawn = reached = None
            for frame in range(900):
                s = m.run_frames(1)
                if s.stop_status == native.STATUS_HALTED and not pressed:
                    m.raise_irq(INT0_POWER)
                    pressed = True
                if drawn is None and len(set(m.framebuffer())) > 1:
                    drawn = frame
                if 0x200000 <= m.cpu().pc < 0x400000:
                    reached = frame
                    break
            self.assertIsNotNone(drawn, "a white screen: the BIOS never drew its intro")
            self.assertLess(drawn, 120, "the intro came far too late")
            self.assertIsNotNone(reached, "the BIOS never handed over to the cartridge")


THEME_CHOICE = 0x006F94     # the player's colour choice for a game, 0..4
THEME_TABLE = 0xFF50B5      # five 16-byte ramps in the retail BIOS (routine 0xFF5086)


@unittest.skipUnless(native.available(), "native core not built")
@unittest.skipUnless(BIOS_PATH.exists(), "there is no BIOS to boot")
class BiosSettingsReachTheGameTests(unittest.TestCase):
    """Whatever the player set on the console's own screens, the game gets it -- in BOTH
    boot modes, and the fast one must hand over exactly what the real boot does.

    ⛔ The fast hand-off used to copy 0x6DD8 out of the saved cell as "the theme". That is
    the BIOS's WORK copy, left by whichever menu drew last; the setting is the one byte
    0x6F94. All five choices gave the same picture (Tixul, 15/12: "être sûr que les
    réglages BIOS, quels qu'ils soient, soient bien pris en compte").
    """

    def _cell(self, choice: int) -> bytes:
        ram = bytearray(native.RAM_SIZE)
        ram[RAM_MARKER - native.RAM_START] = 0xA5
        ram[RAM_MARKER + 1 - native.RAM_START] = 0xA5
        ram[THEME_CHOICE - native.RAM_START] = choice
        # menu leftovers in the work copy -- must NOT be what the game gets
        ram[0x6DD8 - native.RAM_START:0x6DD8 - native.RAM_START + 0x80] = bytes(range(0x80))
        return bytes(ram)

    def _real_boot_theme(self, cell: bytes) -> bytes:
        with native.NativeMachine(_rom(), bios=BIOS_PATH.read_bytes()) as m:
            m.set_battery_ram(cell)
            m.reset(real_bios=True)
            pressed = False
            for _ in range(900):
                s = m.run_frames(1)
                if s.stop_status == native.STATUS_HALTED and not pressed:
                    m.raise_irq(INT0_POWER)
                    pressed = True
                if 0x200000 <= m.cpu().pc < 0x400000:
                    return m.read(0x008380, 0x80)
        self.fail("the real boot never reached the cartridge")

    def _fast_boot_theme(self, cell: bytes) -> bytes:
        import tempfile
        from unittest import mock
        from core import native_session as ns
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "system.ram").write_bytes(cell)
            rom = d / "t.ngc"
            rom.write_bytes(_rom())
            with mock.patch.object(ns, "SYSTEM_RAM_PATH", d / "system.ram"), \
                 mock.patch.object(ns, "SYSTEM_RTC_PATH", d / "system.rtc"):
                s = ns.NativeSession(rom, bios_path=BIOS_PATH, real_bios=False,
                                     clock_mode=ns.CLOCK_PAUSED, autosave=False,
                                     save_path=d / "t.flash", save_to_rom=False)
                try:
                    return s.machine.read(0x008380, 0x80)
                finally:
                    s.close()

    def test_every_colour_choice_reaches_the_game_in_the_FAST_boot(self) -> None:
        bios = BIOS_PATH.read_bytes()
        seen = set()
        for choice in range(5):
            ramp = bios[THEME_TABLE - 0xFF0000 + 16 * choice:][:16]
            got = self._fast_boot_theme(self._cell(choice))
            self.assertEqual(got, ramp * 8, f"colour choice {choice} did not reach the game")
            seen.add(got)
        self.assertEqual(len(seen), 5, "two choices gave the same picture")
        # past 4 the BIOS itself falls back to 0 (0xFF265C)
        self.assertEqual(self._fast_boot_theme(self._cell(5)), bios[THEME_TABLE - 0xFF0000:][:16] * 8)

    def test_the_fast_boot_hands_over_what_the_REAL_boot_does(self) -> None:
        for choice in (0, 3):
            cell = self._cell(choice)
            self.assertEqual(self._fast_boot_theme(cell), self._real_boot_theme(cell),
                             f"choice {choice}: the two boot modes disagree")


if __name__ == "__main__":
    unittest.main()
