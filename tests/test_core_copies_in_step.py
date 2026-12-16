"""The other trees that compile this core must carry the SAME code as `cpp/`.

Five places build the C++ core from their own copy of its sources: the libretro tree
(which Android compiles too), the Packager's `vendor/core`, and the two MCP servers'
`vendor/emulator/cpp`. They drifted silently before (OPEN_ITEMS, 30/08: ~200 lines
behind, SC0BUF fix missing on Android and RetroArch), and mirror netplay cannot even
start between two cores that differ. The Android repository has `check-core-sync.ps1`,
but nothing on THIS side looked: a day spent only in `cpp/` reopened the gap.

Compares CODE, not bytes -- line endings and comments may differ between trees, the same
rule as check-core-sync.ps1. A copy that is not on this machine is skipped (CI has none).
Copies are looked for next to this checkout (sibling NgpCraft_MCP and NgpCraft Packager
checkouts), plus one folder per line in `core_copies.local.txt` at the repository root
(ignored by git: private trees stay private), or only in NGPCRAFT_CORE_COPIES when it is
set (a `;`-separated list of folders holding `src/` and `include/`).

When this goes red: propagate (`reference_ngpc_core_dependants`) or, if a copy is
deliberately behind, say so here -- not by deleting the check.
"""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UPSTREAM = REPO / "cpp"
SIBLINGS = REPO.parent
LOCAL_LIST = REPO / "core_copies.local.txt"

_DEFAULT_COPIES = {
    "Packager vendor": SIBLINGS / "NgpCraft Packager/NgpCraft-Packager/vendor/core",
    "MCP vendor": SIBLINGS / "NgpCraft_MCP/vendor/emulator/cpp",
}


def _copies() -> dict[str, Path]:
    env = os.environ.get("NGPCRAFT_CORE_COPIES")
    if env:
        return {p: Path(p) for p in env.split(";") if p.strip()}
    copies = dict(_DEFAULT_COPIES)
    if LOCAL_LIST.is_file():
        for line in LOCAL_LIST.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                copies[line] = Path(os.path.expanduser(line))
    return copies


_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)


def _code(path: Path) -> list[str]:
    """The file's code: comments out, line endings and blank lines ignored."""
    text = path.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
    text = _COMMENT.sub("", text)
    return [line.rstrip() for line in text.split("\n") if line.strip()]


def _core_files(root: Path) -> list[Path]:
    return sorted([*(root / "src").glob("*.[ch]pp"), *(root / "include").glob("*.h")])


class CoreCopiesInStepTests(unittest.TestCase):

    def test_every_local_copy_carries_the_same_code(self) -> None:
        upstream = {p.relative_to(UPSTREAM).as_posix(): p for p in _core_files(UPSTREAM)}
        self.assertTrue(upstream, "no core sources under cpp/")
        seen = 0
        for name, root in _copies().items():
            if not (root / "src").is_dir():
                continue
            seen += 1
            with self.subTest(copy=name):
                behind = []
                for rel, src in upstream.items():
                    other = root / rel
                    if not other.is_file():
                        behind.append(f"{rel}: missing")
                    elif _code(other) != _code(src):
                        behind.append(f"{rel}: code differs")
                self.assertEqual(behind, [], f"{name} ({root}) is out of step with cpp/")
        if seen == 0:
            self.skipTest("no copy of the core on this machine")


if __name__ == "__main__":
    unittest.main()
