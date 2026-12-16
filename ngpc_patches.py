"""Patches from the online catalogue: recognise the player's ROM, install a patch to be
applied AS THE GAME LOADS, or write a patched copy for good.

Two ways, the player's choice (Settings > Internet & catalogue):

  * INSTALL (the default) -- the patch file goes in `<data>/patches/`, never in the
    player's ROM folder, and is applied in memory every time the game starts
    (core.softpatch, the same code as `Game.ips` beside `Game.ngc`). The ROM file is
    never touched; uninstalling gives the original game back. Several patches may be
    installed for one game (the French build and the debug build of Infinity Cure);
    ONE is active, chosen from the game's right-click menu in the library.
  * PATCHED COPY -- a new file beside the original, `Game [French 1.0].ngc`. The
    original is never modified or replaced, and an existing file is never overwritten.

⛔ A PATCHED GAME HAS ITS OWN SAVE. Before this module, a patched load saved to
`saves/<game>.flash` -- the very file the ORIGINAL game reads back at every launch,
whatever the save mode -- so playing patched and then unpatched handed the patched
save to the original game (and the ROM save mode then wrote it into its .ngc). Now the
save of a patched game is `saves/<game>.<patch>.flash` (`save_path`), the original
keeps its own, and two patches of one game never share one. The first time a patched
game starts while the original has a save, the player chooses: a new game, or a COPY
of the original's save (`snapshot_original_save`; the original is never moved).

⚡ RECOGNISING A ROM THE PLAYER HAS ALREADY PLAYED. This emulator writes a game's save
INTO its .ngc by default (the cartridge is the save), so a played ROM no longer has the
CRC of the clean dump a patch names. The save lives in the small blocks at the top of
each 2 MiB chip (the last 64 KiB, split 32/8/8/16 -- specs/FLASH.md), so a played ROM
is recognised by computing its CRC with some of those blocks put back to erased 0xFF
(`clean_candidates`). Validated on the user's collection: two played copies of Match of
the Millennium (CRC 4C8FC917, B173030A) both give the clean dump's 682A7A7B.

No Qt here; ngpc_shell asks the questions.
"""

from __future__ import annotations

import json
import re
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

from core import flash_file
from core import softpatch

CHIP = 0x200000
CHIP1_BASE = 0x800000
# The small blocks at the top of a chip, as (offset from the 64 KiB block, length).
SAVE_PIECES = ((0x0000, 0x8000), (0x8000, 0x2000), (0xA000, 0x2000), (0xC000, 0x4000))
STANDARD_SIZES = (0x80000, 0x100000, 0x200000, 0x400000)

SAVE_ASK, SAVE_NEW, SAVE_COPY = "ask", "new", "copy"


# ---- recognising a ROM ---------------------------------------------------------------
def _pieces(n: int) -> list[tuple[int, int]]:
    """The save blocks inside an image of `n` bytes: the top 64 KiB of each chip."""
    out = []
    ends = [min(n, CHIP)] + ([n] if n > CHIP else [])
    for end in ends:
        if end >= 0x10000:
            out += [(end - 0x10000 + o, l) for o, l in SAVE_PIECES]
    return sorted(set(out))


def clean_candidates(data: bytes) -> dict[int, tuple[int, tuple[int, ...]]]:
    """{CRC32: (length, erased pieces)} of every way this image could be a clean dump
    with a save written on top: as it is, and with any subset of the save blocks back
    to 0xFF, at its own length and at the standard sizes below it (a save written above
    an under-filled image makes the file grow)."""
    out: dict[int, tuple[int, tuple[int, ...]]] = {}
    lengths = [len(data)] + [s for s in STANDARD_SIZES if s < len(data)]
    for n in lengths:
        img = data[:n]
        pieces = [p for p in _pieces(n)]
        ff = {p: b"\xFF" * p[1] for p in pieces}

        def walk(i: int, pos: int, crc: int, erased: tuple[int, ...]) -> None:
            if i == len(pieces):
                crc = zlib.crc32(img[pos:], crc)
                out.setdefault(crc, (n, erased))
                return
            off, ln = pieces[i]
            head = zlib.crc32(img[pos:off], crc)
            orig = img[off:off + ln]
            walk(i + 1, off + ln, zlib.crc32(orig, head), erased)
            if orig != ff[pieces[i]]:          # erasing an erased block changes nothing
                walk(i + 1, off + ln, zlib.crc32(ff[pieces[i]], head), erased + (i,))
        walk(0, 0, 0, ())
    return out


def clean_image(data: bytes, length: int, erased: tuple[int, ...]) -> bytes:
    img = bytearray(data[:length])
    pieces = _pieces(length)
    for i in erased:
        off, ln = pieces[i]
        img[off:off + ln] = b"\xFF" * ln
    return bytes(img)


@dataclass
class Match:
    kind: str            # "exact" (the clean dump) | "saved" (clean dump + its save)
    clean: bytes         # the clean dump, the base every patch is applied to


def match(data: bytes, crc: int | None, candidates=None) -> Match | None:
    if crc is None:
        return None
    if zlib.crc32(data) == crc:
        return Match("exact", data)
    cands = candidates if candidates is not None else clean_candidates(data)
    if crc in cands:
        n, erased = cands[crc]
        return Match("saved", clean_image(data, n, erased))
    return None


# ---- the library's fingerprints, cached --------------------------------------------------
class Fingerprints:
    """CRC candidates of every library ROM, cached by path + size + mtime: the patches
    page asks "which of my games does this patch fit?" for ~200 ROMs at a time."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        try:
            self._db = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            self._db = {}
        self._dirty = False

    def crcs(self, rom: Path, read) -> set[int]:
        try:
            st = Path(rom).stat() if Path(rom).exists() else None
        except OSError:
            st = None
        stamp = f"{st.st_size}:{int(st.st_mtime)}" if st else ""
        hit = self._db.get(str(rom))
        if hit and hit.get("stamp") == stamp and stamp:
            return set(hit["crcs"])
        data = read(rom)
        crcs = sorted(clean_candidates(data))
        self._db[str(rom)] = {"stamp": stamp, "crcs": crcs}
        self._dirty = True
        return set(crcs)

    def save(self) -> None:
        if self._dirty:
            _write_atomic(self.path, json.dumps(self._db).encode("utf-8"))
            self._dirty = False


# ---- installed patches ---------------------------------------------------------------------
class Registry:
    """`<data>/patches/registry.json`: which patches are installed for which ROM (by
    path, the way the library knows a game), which one is active, and what the player
    chose for its save.

    Re-read from disk at every call: the shell keeps one for the Patches page while
    each launch opens its own to record the save choice, and a copy held in memory
    would write the other's changes away at its next save."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.file = self.root / "registry.json"
        self._load()

    def _load(self) -> None:
        try:
            db = json.loads(self.file.read_text("utf-8"))
            if not isinstance(db.get("roms"), dict):
                raise ValueError
        except FileNotFoundError:
            db = {"roms": {}}
        except (OSError, ValueError, AttributeError) as exc:
            # A damaged registry is NOT silently replaced by an empty one at the next
            # write: it is kept aside, so nothing the player installed is lost unseen.
            if self.file.exists():
                self.file.replace(self.file.with_name(f"registry.damaged-{int(time.time())}.json"))
            print(f"[patches] registry unreadable, kept aside: {exc}")
            db = {"roms": {}}
        self._db = db

    def _save(self) -> None:
        _write_atomic(self.file, json.dumps(self._db, indent=1, ensure_ascii=False).encode("utf-8"))

    def entry(self, rom: Path) -> dict:
        self._load()
        return self._db["roms"].get(str(rom), {})

    def installed(self, rom: Path) -> dict[str, dict]:
        return dict(self.entry(rom).get("installed", {}))

    def active(self, rom: Path) -> tuple[str, dict] | None:
        e = self.entry(rom)
        pid = e.get("active")
        info = e.get("installed", {}).get(pid) if pid else None
        return (pid, info) if info else None

    def roms_with(self, patch_id: str) -> list[str]:
        self._load()
        return [r for r, e in self._db["roms"].items() if patch_id in e.get("installed", {})]

    def install(self, rom: Path, patch, data: bytes, how: str) -> None:
        """Keep the patch file and make it the active one for this ROM."""
        self.root.mkdir(parents=True, exist_ok=True)
        self._load()
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", patch.id)[:60] + (".bps" if data.startswith(b"BPS1") else ".ips")
        _write_atomic(self.root / name, data)
        e = self._db["roms"].setdefault(str(rom), {"installed": {}, "saves": {}})
        e.setdefault("installed", {})[patch.id] = {
            "file": name, "game": patch.game, "label": patch.label, "kind": patch.kind,
            "version": patch.version, "save_key": patch.save_key, "match": how,
            "base_crc": patch.base_crc, "target_crc": patch.target_crc, "mark": patch.mark}
        e["active"] = patch.id
        self._save()

    def set_active(self, rom: Path, patch_id: str | None) -> None:
        self._load()
        e = self._db["roms"].setdefault(str(rom), {"installed": {}, "saves": {}})
        e["active"] = patch_id if patch_id in e.get("installed", {}) else None
        self._save()

    def uninstall(self, rom: Path, patch_id: str) -> None:
        self._load()
        e = self._db["roms"].get(str(rom))
        if not e or patch_id not in e.get("installed", {}):
            return
        info = e["installed"].pop(patch_id)
        if e.get("active") == patch_id:
            e["active"] = None
        if not any(i.get("file") == info["file"] for r in self._db["roms"].values()
                   for i in r.get("installed", {}).values()):
            (self.root / info["file"]).unlink(missing_ok=True)
        self._save()            # the patched game's SAVE stays: it is the player's

    def patch_bytes(self, info: dict) -> bytes:
        return (self.root / info["file"]).read_bytes()

    def save_choice(self, rom: Path, save_key: str) -> str | None:
        return self.entry(rom).get("saves", {}).get(save_key)

    def set_save_choice(self, rom: Path, save_key: str, choice: str) -> None:
        self._load()
        e = self._db["roms"].setdefault(str(rom), {"installed": {}, "saves": {}})
        e.setdefault("saves", {})[save_key] = choice
        self._save()


# ---- saves -----------------------------------------------------------------------------------
def save_path(original_save: Path, save_key: str) -> Path:
    """`saves/<game>.flash` -> `saves/<game>.<patch>.flash`."""
    key = re.sub(r"[^A-Za-z0-9_-]+", "-", save_key).strip("-") or "patch"
    return original_save.with_name(f"{original_save.stem}.{key}{original_save.suffix}")


def _windows(n: int):
    """(file offset, length, CPU base) of each chip of an image of `n` bytes."""
    yield 0, min(n, CHIP), flash_file.CART_BASE
    if n > CHIP:
        yield CHIP, n - CHIP, CHIP1_BASE


def save_blocks(clean: bytes, played: bytes) -> list[tuple[int, bytes]]:
    """The save written INTO a played ROM, as .flash blocks against its clean dump."""
    n = max(len(clean), len(played))
    a = clean + b"\xFF" * (n - len(clean))
    b = played + b"\xFF" * (n - len(played))
    blocks = []
    for off, ln, base in _windows(n):
        blocks += flash_file.diff_blocks(a[off:off + ln], b[off:off + ln], base)
    return blocks


def original_has_save(raw: bytes, clean: bytes | None, original_save: Path) -> bool:
    """Does the ORIGINAL game have a save: written in its .ngc, or in its own .flash?"""
    if clean is not None and (raw[:len(clean)] != clean or raw[len(clean):].strip(b"\xFF")):
        return True
    try:
        return bool(flash_file.read(original_save))
    except (flash_file.BadFlashFile, OSError):
        return False


def original_save_blocks(raw: bytes, clean: bytes | None, original_save: Path) -> list[tuple[int, bytes]]:
    """The original game's save as .flash blocks: what is written in its .ngc, then its
    own .flash on top (what the emulator restores last wins). Read only.

    A .flash that cannot be read adds nothing: it is the ORIGINAL game's file, never
    touched here, and the player is told what was copied (see the shell)."""
    blocks: dict[int, bytes] = {}
    if clean is not None:
        blocks.update(dict(save_blocks(clean, raw)))
    try:
        blocks.update(dict(flash_file.read(original_save)))
    except (flash_file.BadFlashFile, OSError):
        pass
    return sorted(blocks.items())


def snapshot_original_save(raw: bytes, clean: bytes | None, original_save: Path, dest: Path) -> bool:
    """Start the patched game's save as a COPY of the original game's. The original is
    read, never moved or changed. True if anything was copied."""
    blocks = original_save_blocks(raw, clean, original_save)
    if not blocks:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    flash_file.write(dest, blocks)
    return True


# ---- applying ---------------------------------------------------------------------------------
def apply(base: bytes, patch: bytes, target_crc: int | None = None) -> bytes:
    """core.softpatch, plus the check an IPS cannot do itself when the site gives the
    CRC of the result (the leaderboard patches do)."""
    out = softpatch.apply(base, patch)
    if target_crc is not None and zlib.crc32(out) != target_crc:
        raise softpatch.PatchError(
            f"the patched game is not the expected one (CRC32 {zlib.crc32(out):08X}, "
            f"expected {target_crc:08X})")
    return out


def copy_name(rom: Path, label: str) -> Path:
    """`Game [French 1.0].ngc` beside the original (beside the archive for a zipped
    game), never an existing file."""
    from core.rom_loader import split_member
    archive, member = split_member(rom)
    stem = Path(member).stem if member else archive.stem
    ext = Path(member).suffix if member else archive.suffix
    if ext.lower() not in (".ngc", ".ngp", ".npc"):
        ext = ".ngc"
    tag = re.sub(r'[\\/:*?"<>|\[\]]+', "", label).strip() or "patch"
    base = str(archive.parent / f"{stem} [{tag}]")
    out = Path(f"{base}{ext}")
    n = 2
    while out.exists():
        out = Path(f"{base} ({n}){ext}")
        n += 1
    return out


def write_copy(dest: Path, image: bytes, save: list[tuple[int, bytes]] | None = None) -> Path:
    """The patched game as a cartridge of its own: the save, if the player kept one, is
    written INTO it, the way a cartridge holds its save."""
    img = bytearray(image)
    for addr, data in save or []:
        off = addr - flash_file.CART_BASE if addr < CHIP1_BASE else CHIP + addr - CHIP1_BASE
        if off < 0:
            continue
        if off + len(data) > len(img):
            img.extend(b"\xFF" * (off + len(data) - len(img)))
        img[off:off + len(data)] = data
    if dest.exists():
        raise FileExistsError(dest)
    _write_atomic(dest, bytes(img))
    return dest


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def default_registry() -> Registry:
    import ngpc_paths
    return Registry(ngpc_paths.data_root() / "patches")


def default_fingerprints() -> Fingerprints:
    import ngpc_paths
    return Fingerprints(ngpc_paths.data_root() / "catalogue" / "fingerprints.json")
