"""The tone generator's OCTAVE, settled by SNK's own table.

cpp/src/apu.hpp says the octave cannot be checked from the music alone:
3.072 MHz and 6.144 MHz both give musical notes. SNK's sound driver document
(SNK-SOUNDTECH p8, "Tone Generator Output Frequency") settles it: fc = 3.072 MHz,
f = fc / (n x 32), and the table pairs A 440.00 Hz with n = 0x0DA and middle C
261.63 Hz with n = 0x16F. Registry fact SND-005.
"""

from __future__ import annotations

import re
from pathlib import Path

from core.apu import reset_state, run_until, write_left

ROOT = Path(__file__).resolve().parents[1]


def _core_clock_hz() -> int:
    text = (ROOT / "cpp" / "src" / "apu.hpp").read_text(encoding="utf-8")
    return int(re.search(r"kApuClockHz\s*=\s*(\d+)", text).group(1))


def _measured_hz(n: int) -> float:
    """Latch n on tone channel 0 the way a game does, count the square's edges."""
    state = reset_state()
    state = write_left(state, 0x80 | (n & 0x0F))      # latch: channel 0, tone, low nibble
    state = write_left(state, (n >> 4) & 0x3F)        # data: the high 6 bits
    state = write_left(state, 0x90)                   # channel 0 volume: full
    clocks = 64 * 32 * n                              # 64 whole periods
    _, samples = run_until(state, clocks)
    edges = [t for t in range(1, len(samples)) if (samples[t - 1][0] > 0) != (samples[t][0] > 0)]
    half_periods = len(edges) - 1
    return _core_clock_hz() * half_periods / (2 * (edges[-1] - edges[0]))


def test_the_core_clock_is_snks_fc() -> None:
    assert _core_clock_hz() == 3_072_000


def test_snk_table_A440_is_n_0x0DA() -> None:
    assert abs(_measured_hz(0x0DA) - 440.00) < 1.5


def test_snk_table_middle_C_is_n_0x16F() -> None:
    assert abs(_measured_hz(0x16F) - 261.63) < 1.0
