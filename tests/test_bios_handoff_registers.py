"""What the real BIOS leaves in the registers at cart entry. MEASURED ON SILICON.

We used to hand the cartridge eight zeros. That is not a neutral default -- it is a
wrong one, and it broke a game.

Puyo Pop's init loop clears both tilemaps at once:

    ld  XIZ, 0x9000
    loop:  ldw (XIZ+), 0        ; SCR1
           ldw (XIX+), 0        ; ... and NOTHING IN THE CARTRIDGE SETS XIX
           djnz BC, loop        ; 1024 times

On hardware XIX points INTO THE BIOS ROM, which is read-only, so those 1024 writes are
DISCARDED and the loop is harmless. With our zero they swept the I/O PAGE and wiped the
timer registers: timer 3 stopped, the Z80 took no interrupt, the sound driver never
answered the handshake at 0x70DE, and the main CPU spun forever on a blank screen.

⛔ THE WORKING HYPOTHESIS WAS WRONG, AND IT "WORKED".  We guessed XIX = 0x9800 (SCR2's
base -- exactly the right size for a 1024-word clear). Forcing it made the game boot,
which felt like proof. It was not: 0x9800 and 0xFF23C3 have exactly one thing in
common, and it is that NEITHER IS THE I/O PAGE. `hw_entry_regs` was
flashed to settle it, and the console refuted the guess.

⚠️ TWO FLASHES, AND THEY DISAGREED -- which is itself the finding. Six registers came
back identical both times. XDE and XHL did not (0x00006BFF then 0x002040FF; 0x50).
They are BIOS scratch, no cartridge can depend on them, and they are NOT seeded:
freezing one sample of a value that does not reproduce is a coin toss wearing a fact's
clothes.
"""

from __future__ import annotations

import unittest

from core import native

XWA, XBC, XDE, XHL, XIX, XIY, XIZ, XSP = range(8)

# Stable across both flashes.
MEASURED = {
    XIX: 0x00FF23C3,
    XIY: 0x00FF23DF,
    XIZ: 0x00006480,
    XWA: 0x000000DD,
    XBC: 0x00200018,
    XSP: 0x00006C00,   # the ROM prints 0x6BFC, its own prologue having pushed 4 bytes
}
NAMES = {XWA: "XWA", XBC: "XBC", XDE: "XDE", XHL: "XHL",
         XIX: "XIX", XIY: "XIY", XIZ: "XIZ", XSP: "XSP"}


def _rom() -> bytes:
    rom = bytearray(0x400)
    rom[0x1C:0x20] = (0x200020).to_bytes(4, "little")
    rom[0x20] = 0x00                                    # nop
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built")
class BiosHandoffRegisterTests(unittest.TestCase):
    def test_the_cart_sees_the_registers_the_console_reported(self) -> None:
        with native.NativeMachine(_rom()) as m:
            m.reset(bios_handoff=True)
            cpu = m.cpu()
            for idx, want in MEASURED.items():
                self.assertEqual(
                    cpu.regs[idx], want,
                    f"{NAMES[idx]} at cart entry is {cpu.regs[idx]:#010x}, "
                    f"but the console says {want:#010x}",
                )

    def test_xix_points_into_the_bios_where_a_stray_write_is_HARMLESS(self) -> None:
        """The whole point. A cart that clears memory through XIX must do no damage.

        This is the assertion that actually protects Puyo Pop: not the exact value,
        but the fact that it lands in read-only space. A future 'tidy-up' that zeroed
        XIX again would sail past an equality check on a constant it also changed --
        it cannot sail past this one.
        """
        with native.NativeMachine(_rom()) as m:
            m.reset(bios_handoff=True)
            xix = m.cpu().regs[XIX]
            self.assertGreaterEqual(
                xix, 0xFF0000,
                "XIX must land in the BIOS, where a cart's stray writes are discarded. "
                "Zero puts it on the I/O page, and Puyo Pop wipes its own timers.",
            )

    def test_the_registers_that_VARY_on_hardware_are_left_alone(self) -> None:
        """XDE and XHL differed between two power-ons. We do not invent them."""
        with native.NativeMachine(_rom()) as m:
            m.reset(bios_handoff=True)
            cpu = m.cpu()
            for idx in (XDE, XHL):
                self.assertEqual(
                    cpu.regs[idx], 0,
                    f"{NAMES[idx]} was seeded from a single sample of a value the "
                    "console does not reproduce",
                )

    def test_a_cart_run_WITHOUT_the_handoff_still_gets_nothing(self) -> None:
        """`bios_handoff=False` means "run the real BIOS" -- it must seed nothing."""
        with native.NativeMachine(_rom()) as m:
            m.reset(bios_handoff=False)
            cpu = m.cpu()
            for idx in range(8):
                self.assertEqual(cpu.regs[idx], 0, f"{NAMES[idx]} was seeded anyway")



def _rom_with_header() -> bytes:
    rom = bytearray(0x80000)                            # 512 KiB, like hw_test_entry_page
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x20:0x23] = bytes([0x34, 0x12, 0x05])          # software ID, version
    rom[0x23] = 0x00                                    # mono system byte
    rom[0x24:0x30] = b"ENTRY_PG    "
    rom[0x40] = 0x00                                    # nop
    return bytes(rom)


@unittest.skipUnless(native.available(), "native core not built")
class BiosHandoffSystemPageTests(unittest.TestCase):
    """The system page at the cart's FIRST instruction (console 2026-12-16,
    HW-test/hw_test_entry_page: everything copied before any write)."""

    def test_the_header_is_copied_like_the_bios_does(self) -> None:
        with native.NativeMachine(_rom_with_header()) as m:
            m.reset(bios_handoff=True)
            self.assertEqual(m.read(0x6C00, 8), bytes([0x40, 0x00, 0x20, 0x00, 0x34, 0x12, 0x05, 0x00]),
                             "entry, ID, version -- and 0x6C07 stays 00, the system byte goes to 0x6F90")
            self.assertEqual(m.read(0x6C08, 12), b"ENTRY_PG    ")
            self.assertEqual(m.read(0x6F90, 1)[0], 0x00)

    def test_the_constant_bytes_the_console_showed(self) -> None:
        with native.NativeMachine(_rom_with_header()) as m:
            m.reset(bios_handoff=True)
            self.assertEqual(m.read(0x6C18, 4), bytes([0xC1, 0x01, 0x58, 0x02]))
            self.assertEqual(m.read(0x6C24, 2), bytes([0x0A, 0xDC]))
            self.assertEqual(m.read(0x6C7A, 4), bytes([0xA5, 0xA5, 0xA5, 0x5A]))
            self.assertEqual(m.read(0x6DD8, 8), bytes([0xFF, 0x0F, 0xDD, 0x0D, 0xBB, 0x0B, 0x99, 0x09]))
            self.assertEqual(m.read(0x6F84, 3), bytes([0x40, 0x00, 0x00]), "6F84 = 40, 6F86 = 00")
            self.assertEqual(m.read(0x00B2, 1)[0], 0x01)
            self.assertEqual(m.read(0x00BC, 1)[0], 0xFC)
            self.assertEqual(m.read(0x8102, 2), bytes([0x04, 0x07]))
            self.assertEqual(m.read(0x87F4, 1)[0], 0x80)

    def test_the_k1ge_level_tables_and_the_reserved_ports(self) -> None:
        """K1GE-015 / -012 / -013 (conformite/, 17/12). All 24 bytes 0x8100-0x8117 as
        the console read them -- SC1PLT.1x (0x810D-F) and SC2PLT.1x (0x8115-7) keep
        their initial 07, the hand-off used to leave them at 00 -- and the two reserved
        K2GE cells 0x87E0 = 01, 0x87FE = 1F (console lines 87E0 / 87F8)."""
        with native.NativeMachine(_rom_with_header()) as m:
            m.reset(bios_handoff=True)
            self.assertEqual(m.read(0x8100, 24), bytes.fromhex(
                "0000040704070700" "0707070707070707" "0700000000070707"))
            self.assertEqual(m.read(0x87E0, 1)[0], 0x01)
            self.assertEqual(m.read(0x87FE, 1)[0], 0x1F)

    def test_ledfrq_powers_up_at_0x80(self) -> None:
        """K1GE-011: LEDFRQ (0x8402) resets to 0x80 = 1.3 s; it was left at 00."""
        with native.NativeMachine(_rom_with_header()) as m:
            m.reset(bios_handoff=False)
            self.assertEqual(m.read(0x8400, 3), bytes([0xFF, 0x00, 0x80]))
            self.assertEqual(m.read(0x8101, 3), b"\x07\x07\x07",
                             "K1GE-015: the user level cells power up at 07")

    def test_6F92_and_6E86_follow_the_flash_card_type(self) -> None:
        with native.NativeMachine(_rom_with_header()) as m:
            m.reset(bios_handoff=True)
            t = m.read(0x6C58, 1)[0]
            self.assertEqual(t, 1, "a 512 KiB cart is a 4 Mbit chip")
            self.assertEqual(m.read(0x6F92, 1)[0], t, "console: 01")
            self.assertEqual(m.read(0x6E86, 1)[0], 0x0A, "console: 0A")

    def test_sr_has_Z_set_at_entry(self) -> None:
        with native.NativeMachine(_rom_with_header()) as m:
            m.reset(bios_handoff=True)
            self.assertTrue(m.cpu().flags & 0x40, "console SR = F840")


if __name__ == "__main__":
    unittest.main()
