"""The cost of one memory access, region by region, against the console (03/11/2026).

hw_calibration/a_acces_calib_v23.ngc times 512 copies of one access with RAS.V/RAS.H
as the clock; hw_calibration/a_rash_calib_v22.ngc reads RAS.H in a burst. On silicon, a
K2GE register or SFR access costs exactly what a RAM access costs, a control-register
write is not throttled like VRAM, and a VRAM read during active display is. Before the
fix the core ran the v22 loops 5-10 % too fast. See hw_calibration/access_gate.py.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hw_calibration"))

from core import native  # noqa: E402

BIOS = ROOT / "bios.bin"
pytestmark = [
    pytest.mark.skipif(not native.available(), reason="native core not built"),
    pytest.mark.skipif(not BIOS.is_file(), reason="needs the retail bios.bin (gitignored)"),
]


@pytest.fixture(scope="module")
def gate():
    import access_gate
    return access_gate


@pytest.fixture(scope="module")
def silicon_run(gate):
    # The default silicon model, exactly as the app runs it (no extra setter).
    from core import native as nat
    bios = BIOS.read_bytes()

    def run(rom_path, frames):
        m = nat.NativeMachine(rom_path.read_bytes(), bios=bios)
        m.set_timing_silicon()
        m.reset(bios_handoff=True)
        for _ in range(frames):
            m.write(0x00B0, bytes([0]))
            m.run_frames(1)
        return m
    return run


def test_v22_raster_burst_matches_the_console(gate, silicon_run):
    # A window of ~174.5 lines: the count of line changes in test A ALTERNATES 175 / 174
    # from one pass to the next (measured 2026-12-16, same sequence before and after
    # RAS.V = line + 1, INT-454); which pass frame 400 lands on is a matter of phase.
    # The console photo showed 175 for one pass. Everything else is exact.
    got = gate.read_v22(silicon_run)
    want = dict(gate.V22_SILICON)
    assert got["A changements"] in (want.pop("A changements"), gate.V22_SILICON["A changements"] - 1)
    got.pop("A changements")
    assert got == want


@pytest.mark.parametrize("test_id", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11])
def test_v23_access_cost_matches_the_console(gate, silicon_run, test_id):
    """All eleven, since the event-level bus (chantier BUS, 15/12/2026): 9 (ROM word
    read) and 10 (SFR read) were 4 cy cheap under the old credit model -- the console's
    hw_test_bus then showed why: SFRs sit on an 8-bit bus and the cartridge is 8-bit."""
    got = gate.read_v23(silicon_run)[test_id]
    assert got == pytest.approx(gate.V23_SILICON[test_id], abs=0.1), gate.V23_LABELS[test_id]


def test_disarmed_model_still_shows_the_gap_the_console_found(gate):
    """The bench must still bite: with the K2GE access model off, a VRAM read during
    active display loses its 4 cy wait (v23 line 8: 20 instead of 23.95). Under the old
    credit model v22 showed it too (175 -> 167); the bus model absorbs most of that."""
    run = gate.make_runner(False, 0)
    assert gate.read_v23(run)[8] == pytest.approx(gate.V23_SILICON[8] - 4.0, abs=0.1)
