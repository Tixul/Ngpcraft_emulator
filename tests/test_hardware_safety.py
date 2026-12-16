"""The two hardware-safety findings, and the line between reporting and enforcing.

Both contracts come from SNK's SysPro/ngpcspec documentation:

* user RAM ends at 0x6BFF, so a descending user stack starts at 0x6C00 and a
  cartridge that leaves XSP above it pushes into the BIOS's own page;
* I/O 0x006F must receive 0x4E periodically, and the retail BIOS hands the
  console over with the watchdog ARMED (WDMOD=0xF0), so that is the cart's duty.

The core used to model neither: the watchdog register was a byte nobody aged,
and the stack was nobody's business. A GB2NGP build that reset a real console
therefore played happily in emulation.

What it does now is COUNT them. Neither halts a console at the instruction that
commits it -- the stack overwrite corrupts something for later, the watchdog
raises INTWD -- so neither halts this one, and an emulator that stopped there
would be reporting a crash the hardware does not have. `set_hw_guard` is the
opt-in for the callers that do want a verdict.

⚖️ AND THE WATCHDOG NOW DOES WHAT A CONSOLE DOES (15/12, ROM hw_test_conformite,
test B): starved for 2^22 clocks -- WDMOD<WDTP> = 11, what the BIOS leaves -- it
takes INTWD, vector 9, and the BIOS's handler switches the console off. The console
went dark after 8 050 lines, 1.2 % from 2^22. The old figure here (one CPU second,
6 144 000, taken from another emulator) and "the ROM keeps running" are both gone.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from core import native


ENTRY = 0x200040
HLE_BIOS = Path(__file__).resolve().parents[1] / "hle_bios" / "bios_hle.bin"

# `jr $`: five cycles, forever. The cheapest way to spend a lot of machine time.
SPIN = b"\x68\xFE"
# ldb (0x6F),0x4E -- the refresh, three bytes.
FEED = b"\x08\x6F\x4E"
# One watchdog period at the hand-off's WDMOD = F0H is 2^22 clocks; the spin
# retires ~840 000 instructions in it.
PERIOD = 1 << 22
INSTRS_PER_PERIOD = PERIOD // 5


def _rom(code: bytes) -> bytes:
    image = bytearray(b"\x00" * max(0x100, 0x40 + len(code)))
    image[0x1C:0x20] = ENTRY.to_bytes(4, "little")
    image[0x23] = 0x10
    image[0x40:0x40 + len(code)] = code
    return bytes(image)


def _machine(code: bytes, *, guard: int = 0, bios: bool = False) -> native.NativeMachine:
    # A console always has its BIOS, and the bite goes THROUGH it (vector 9): the
    # tests that follow the bite load the clean-room one.
    image = HLE_BIOS.read_bytes() if bios else None
    machine = native.NativeMachine(_rom(code), bios=image)
    machine.reset(bios_handoff=False)
    machine.set_hw_guard(guard)
    # Nothing in these ROMs services an interrupt, and the vector table is zeroed:
    # mask them off so what is measured is the watchdog and nothing else.
    cpu = machine.cpu()
    cpu.iff_level = 7
    machine.set_cpu(cpu)
    return machine


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class WatchdogTests(unittest.TestCase):
    def test_a_starved_watchdog_bites_after_2_22_clocks(self) -> None:
        with _machine(SPIN, bios=True) as machine:
            machine.run(2 * INSTRS_PER_PERIOD, record=False)
            found = machine.hw_violations(native.HW_WATCHDOG)
            samples = machine.hw_violation_samples()

        self.assertGreaterEqual(found, 1)
        self.assertEqual(samples[0].kind, native.HW_WATCHDOG)
        self.assertEqual(samples[0].kind_name, "watchdog-starved")
        self.assertEqual(samples[0].detail, PERIOD)
        # It fired at one period, not at some multiple or fraction of it.
        self.assertGreater(samples[0].cycle, PERIOD - 1000)
        self.assertLess(samples[0].cycle, PERIOD + 1000)

    def test_the_bite_takes_INTWD_and_the_bios_switches_the_console_off(self) -> None:
        with _machine(SPIN, bios=True) as machine:
            machine.run(2 * INSTRS_PER_PERIOD, record=False)
            cpu = machine.cpu()
            bites = machine.hw_violations(native.HW_WATCHDOG)
        # Off = the BIOS's power-down loop: every interrupt masked, parked on a HALT,
        # in BIOS code -- and it switched the watchdog off first, so it bit ONCE.
        self.assertGreaterEqual(cpu.pc, 0xFF0000)
        self.assertEqual(cpu.iff_level, 7)
        self.assertEqual(bites, 1)

    def test_WDTP_picks_the_period(self) -> None:
        # WDMOD = 80H: armed, WDTP = 00 -> 2^16 clocks (Toshiba 3.13).
        with _machine(b"\x08\x6E\x80" + SPIN, bios=True) as machine:
            machine.run(INSTRS_PER_PERIOD, record=False)
            samples = machine.hw_violation_samples()
        self.assertEqual(samples[0].detail, 1 << 16)
        self.assertGreater(samples[0].cycle, (1 << 16) - 100)
        self.assertLess(samples[0].cycle, (1 << 16) + 200)

    def test_refreshing_0x4e_keeps_it_quiet(self) -> None:
        with _machine(FEED + b"\x68\xFB") as machine:      # feed; jr back to the feed
            summary, _ = machine.run(2 * INSTRS_PER_PERIOD, record=False)
            self.assertEqual(machine.hw_violations(native.HW_WATCHDOG), 0)
        self.assertEqual(summary.stop_status, native.STATUS_COUNT_REACHED)

    def test_b1_disables_it_the_way_the_retail_bios_does(self) -> None:
        # WDMOD=0x14 then WDCR=0xB1 is what the BIOS writes at 0xFF215D/0xFF2160,
        # and what the Toshiba startup emits. A console with the watchdog switched
        # off may spin forever, and must not be accused of anything.
        code = b"\x08\x6E\x14\x08\x6F\xB1" + SPIN
        with _machine(code) as machine:
            machine.run(2 * INSTRS_PER_PERIOD, record=False)
            self.assertEqual(machine.hw_violations(native.HW_WATCHDOG), 0)

    # PWR-409 (Toshiba TMP95C061 p176-180): off takes WDTE = 0 AND B1H; one alone
    # does nothing. And only 4EH clears the counter -- rewriting WDMOD does not.
    def test_WDTE_0_alone_does_not_switch_it_off(self) -> None:
        with _machine(b"\x08\x6E\x70" + SPIN) as machine:          # WDMOD = 70H, no B1H
            machine.run(2 * INSTRS_PER_PERIOD, record=False)
            self.assertGreaterEqual(machine.hw_violations(native.HW_WATCHDOG), 1)

    def test_B1_alone_does_not_switch_it_off(self) -> None:
        with _machine(b"\x08\x6F\xB1" + SPIN) as machine:          # WDTE still 1
            machine.run(2 * INSTRS_PER_PERIOD, record=False)
            self.assertGreaterEqual(machine.hw_violations(native.HW_WATCHDOG), 1)

    def test_rewriting_WDMOD_is_not_a_refresh(self) -> None:
        with _machine(b"\x08\x6E\xF0\x68\xFB") as machine:        # WDMOD = F0H; jr back
            machine.run(2 * INSTRS_PER_PERIOD, record=False)
            self.assertGreaterEqual(machine.hw_violations(native.HW_WATCHDOG), 1)

    def test_shortening_the_period_does_not_bite_at_once(self) -> None:
        # The retail BIOS's own sequence, a period in: WDMOD = 14H (2^16) then B1H.
        # The counter is already past 2^16; the bite is a stage OVERFLOW, so there
        # is none in between -- the first model bit there and broke every save.
        spin_half = b"\x68\xFE"
        with _machine(spin_half) as machine:
            # counter ~2^21 + 5000: well past 2^16, and NOT next to a 2^16 boundary
            # (one instruction from a real stage overflow a bite would be right).
            machine.run(INSTRS_PER_PERIOD // 2 + 1000, record=False)
            machine.write(0x200100, b"\x08\x6E\x14\x08\x6F\xB1" + SPIN)
            cpu = machine.cpu(); cpu.pc = 0x200100; machine.set_cpu(cpu)
            machine.run(2 * INSTRS_PER_PERIOD, record=False)
            self.assertEqual(machine.hw_violations(native.HW_WATCHDOG), 0)

    def test_the_gate_turns_it_into_a_verdict(self) -> None:
        with _machine(SPIN, guard=native.HW_WATCHDOG) as machine:
            summary, _ = machine.run(2 * INSTRS_PER_PERIOD, record=False)

        self.assertEqual(summary.stop_status, native.STATUS_WATCHDOG_RESET)
        self.assertEqual(native.status_name(summary.stop_status), "watchdog-reset")
        self.assertGreater(summary.total_cycles, PERIOD - 1000)
        self.assertLess(summary.total_cycles, PERIOD + 1000)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
class SystemStackTests(unittest.TestCase):
    # ld XSP,0x00006EFF -- the broken GB2NGP startup, then spin.
    BROKEN = b"\x47\xFF\x6E\x00\x00" + SPIN
    # ld XSP,0x00006C00 -- the fixed one. Valid: a push pre-decrements to 0x6BFF.
    FIXED = b"\x47\x00\x6C\x00\x00" + SPIN

    def test_a_cart_stack_in_the_system_page_is_reported(self) -> None:
        with _machine(self.BROKEN) as machine:
            summary, records = machine.run(4)
            samples = machine.hw_violation_samples()

        self.assertEqual(summary.stop_status, native.STATUS_COUNT_REACHED)
        self.assertEqual(records[0].status, native.STATUS_OK)
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0].kind_name, "system-stack")
        self.assertEqual(samples[0].pc, ENTRY)        # the code that moved XSP
        self.assertEqual(samples[0].detail, 0x6EFF)   # where it left it

    def test_it_reports_the_crossing_and_not_every_instruction_after_it(self) -> None:
        with _machine(self.BROKEN) as machine:
            machine.run(50_000, record=False)
            self.assertEqual(machine.hw_violations(native.HW_SYSTEM_STACK), 1)

    def test_the_exclusive_boundary_is_not_a_finding(self) -> None:
        with _machine(self.FIXED) as machine:
            machine.run(50_000, record=False)
            xsp = machine.cpu().regs[native.REG_NAMES.index("xsp")]
            self.assertEqual(machine.hw_violations(native.HW_SYSTEM_STACK), 0)
        self.assertEqual(xsp, 0x6C00)

    def test_the_gate_turns_it_into_a_verdict(self) -> None:
        with _machine(self.BROKEN, guard=native.HW_SYSTEM_STACK) as machine:
            summary, records = machine.run(8)

        self.assertEqual(summary.stop_status, native.STATUS_SYSTEM_STACK_VIOLATION)
        self.assertEqual(native.status_name(summary.stop_status), "system-stack-violation")
        self.assertEqual(summary.stop_pc, ENTRY)
        self.assertEqual(records[-1].status, native.STATUS_SYSTEM_STACK_VIOLATION)

    def test_the_two_builds_are_told_apart_by_the_same_core(self) -> None:
        """The whole point: one core, two builds, opposite verdicts."""
        verdicts = {}
        for name, code in (("broken", self.BROKEN), ("fixed", self.FIXED)):
            with _machine(code, guard=native.HW_SYSTEM_STACK) as machine:
                summary, _ = machine.run(50_000, record=False)
                verdicts[name] = native.status_name(summary.stop_status)

        self.assertEqual(verdicts["broken"], "system-stack-violation")
        self.assertEqual(verdicts["fixed"], "count-reached")


if __name__ == "__main__":
    unittest.main()
