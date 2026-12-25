"""The calibration ROMs of hw_calibration/, replayed against their recorded console shots.

Every number below was read on the console (hw_calibration/README.md, register source
MES-HWCAL). The benches (corpus_gate.py, v18_gate.py ... v21_gate.py) print the whole
table; this file pins what the conformity register calls "conforme":

* the 26-case corpus (v2, v8, v10, v11, v12): every case within 1 % of silicon;
* v18 / v19: the cost of one interrupt is flat (~111 cy) whatever the interrupted loop;
* v20: LDIR byte and word cost the same (14 cy/item), the division latency is fixed;
* v21: a block copy pays +4 cy/item to read its source in the cartridge, nothing to
  write its destination in VRAM.

* v3 / v20 page 3: a CPU write to VRAM during active display is throttled by ~3 cycles
  per ACCESS (word = byte). Until 16/12/2026 the core billed 7 (vram_wait 10, register
  fact VIDEO-102); 4 puts both shots back on the console.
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
def corpus():
    import corpus_gate as cg
    run = cg.make_runner(False, 0)          # the shipped silicon model, nothing armed
    key = cg.digit_map(run)
    return {e["name"]: (e, cg.read_rom(run, key, e)) for e in cg.CORPUS}


def _corpus_names():
    import corpus_gate as cg
    return [e["name"] for e in cg.CORPUS]


@pytest.mark.parametrize("name", _corpus_names())
def test_corpus_cases_are_within_one_percent_of_the_console(corpus, name):
    entry, got = corpus[name]
    for label, si in entry["silicon"].items():
        assert got[label], f"{name} {label}: unreadable"
        dev = abs(got[label] / si - 1.0) * 100.0
        assert dev < 1.0, f"{name} {label}: core {got[label]} vs console {si} ({dev:.2f} %)"


def test_v18_interrupt_fixed_cost_is_the_console_s_111_cycles():
    import v18_gate as g
    v = g.read_core(windows=9)
    assert v["RASV"] == 198
    costs = g.per_irq(v["W0"], [v["N0"], v["N8"], v["N24"]])
    slope, fixed, _ = g.fit(list(g.NOPS), costs)
    assert fixed == pytest.approx(111.1, abs=1.5)       # console: 111.1 cy
    assert slope == pytest.approx(4.03, abs=0.2)        # console: 4.03 cy per nop


def test_v19_interrupt_cost_does_not_depend_on_the_interrupted_loop():
    """The "rebate" (an IRQ refilling the queue of the interrupted code) was refuted on
    silicon: 112.6 / 112.0 / 110.7 / 110.5 cy, contrast +1.5."""
    import v19_gate as g
    v = g.read_core(windows=9)
    cost = g.per_irq([v[k] for k in ("W1", "W2", "W3", "W5")],
                     [v[k] for k in ("I1", "I2", "I3", "I5")])
    for got, si in zip(cost, (112.6, 112.0, 110.7, 110.5)):
        assert got == pytest.approx(si, abs=1.5)
    assert max(cost) - min(cost) < 4.0                  # flat (models predicted +12/+18)


@pytest.fixture(scope="module")
def v20():
    import v20_gate as g
    return g.derive(g.read_core())


def test_v20_ldir_byte_and_word_cost_the_same_seven_states(v20):
    assert v20["ldirb"] == pytest.approx(14.12, abs=0.3)
    assert v20["ldirw"] == pytest.approx(14.16, abs=0.3)


def test_v20_a_load_after_a_block_copy_costs_what_it_costs_without(v20):
    assert v20["apres_bloc"] - v20["sans_bloc"] == pytest.approx(0.0, abs=0.2)


def test_v20_vram_write_throttle_is_per_access_and_about_three_cycles(v20):
    assert v20["thr_octet"] == pytest.approx(2.95, abs=0.3)      # console 2.95
    assert v20["thr_mot"] == pytest.approx(2.95, abs=0.3)        # console 2.95, ratio 1.00


def test_v3_vram_write_loop_runs_at_the_console_s_speed(corpus):
    import corpus_gate as cg
    run = cg.make_runner(False, 0)
    got = cg.read_rom(run, cg.digit_map(run),
                      dict(rom="a_cpu_calib_v3.ngc", blocks=10, rows={"MEM": 8, "VWR": 9}))
    assert got["MEM"] == pytest.approx(471, rel=0.01)
    assert got["VWR"] == pytest.approx(452, rel=0.01)           # was 422 with vram_wait 10


def test_v20_division_latency_is_fixed(v20):
    lo, hi = min(v20["div"]), max(v20["div"])
    assert hi - lo < 0.1                                # console: spread 0.02 cy
    assert v20["div"][0] == pytest.approx(87.08, rel=0.025)


def test_v21_block_source_in_cart_costs_four_cycles_destination_vram_nothing():
    import v21_gate as g
    v = g.read_core()
    d = {k: g.per_iter(v, k + "1", k + "2") for k in ("RR", "RV", "OR", "OV")}
    assert d["RR"] == pytest.approx(14.04, abs=0.3)
    assert d["RV"] - d["RR"] == pytest.approx(0.08, abs=0.3)
    assert d["OR"] - d["RR"] == pytest.approx(4.12, abs=0.3)
    assert d["OV"] - d["RR"] == pytest.approx(4.12, abs=0.3)
