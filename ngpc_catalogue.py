"""The online catalogue: homebrew games and patches published by www.ngpc-dev.com.

NOTHING HERE RUNS WITHOUT THE PLAYER'S CONSENT. The shell asks once (see
`cfg.catalogue_enabled`); until the answer is yes this module is never called, and
with a no it never is. The emulator works offline exactly as before.

Two lists, two sources, both the site's own public data -- nothing is copied into
this repository, nothing is re-hosted, and every card links back to the site:

  * GAMES   -- https://www.ngpc-dev.com/catalog.json, the feed the site publishes
    for its cartridge store (the Wi-Fi adapter). A game is in it only when its
    AUTHOR ticked "List this game in the cartridge store" on the game's admin page.
    That box is the author's consent, so it is the rule here too: not ticked, not
    shown. The player can still find every other game on the site itself.
  * PATCHES -- two families:
      - translations and fixes: the site's public `patches` collection
        (https://www.ngpc-dev.com/patches/ is the page that lists them);
      - online-leaderboard patches for RETAIL games (Metal Slug, Pac-Man...). The
        site files them among its games, but they are patches: the game page says
        "Retail cartridge + leaderboard patch", the site hosts no ROM for them, and
        `/<slug>/patch/` is an in-browser patcher. That patcher page is the test --
        no patcher, not a patch -- and it also names the clean dump the patch
        expects (size + CRC32) and the CRC of the result.

What is kept on disk (`<data>/catalogue/`): the last list fetched, the images it
showed, and which entries the player has already seen (for the NEW / UPDATED marks).
No ROM, ever: the games list links to the author's page, and a patch is downloaded
only when the player asks for it (ngpc_patches).

No Qt in this module, like ngpc_library: the network part runs on a plain thread and
the whole thing is unit-testable without a UI.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path

SITE = "https://www.ngpc-dev.com"
CATALOG_URL = SITE + "/catalog.json"
PATCHES_PAGE = SITE + "/patches/"
FIRESTORE = ("https://firestore.googleapis.com/v1/projects/ngpc-leaderboard/"
             "databases/(default)/documents/")

# Every address this module will fetch or hand to the browser. Anything else in the
# site's data is dropped, not followed: the list is somebody else's data.
FETCH_HOSTS = {"www.ngpc-dev.com", "ngpc-dev.com", "firestore.googleapis.com",
               "firebasestorage.googleapis.com"}
LINK_HOSTS = {"www.ngpc-dev.com", "ngpc-dev.com"}

MAX_JSON = 2 * 1024 * 1024
MAX_PAGE = 512 * 1024
MAX_IMAGE = 1024 * 1024
MAX_PATCH = 8 * 1024 * 1024
MAX_TEXT = 1200

_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")


def host_ok(url: str, hosts: set[str] = FETCH_HOSTS) -> bool:
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return u.scheme == "https" and (u.hostname or "") in hosts


def _text(v, limit: int = MAX_TEXT) -> str:
    return " ".join(str(v or "").split())[:limit]


# ---- the two kinds of entry ---------------------------------------------------------
@dataclass
class Game:
    slug: str
    name: str
    author: str = ""
    version: str = ""
    rom_rev: int = 0
    blurb: str = ""
    description: str = ""
    added: str = ""
    images: list[str] = field(default_factory=list)   # https URLs, first = the card's
    path: str = ""                  # the game's page on the site, from site_path(); "" = /<slug>/

    @property
    def page(self) -> str:
        """The game's page, chosen the way the site's own tiles choose it (site_path).

        It used to be /games/about/?g=<slug> for every game. That page only exists for
        the site's SINGLE-PLAYER section: the games in catalog.json are leaderboard
        games, whose page is /<slug>/ -- so every link landed on an empty "Game" page."""
        if self.path and _path_ok(self.path):
            return SITE + self.path
        return f"{SITE}/{urllib.parse.quote(self.slug)}/"

    @property
    def mark(self) -> str:
        """What the player has seen of it: changes when the author ships a new ROM."""
        return f"{self.rom_rev}"


@dataclass
class Patch:
    id: str
    kind: str                       # "translation" | "scores"
    game: str                       # the game it applies to
    language: str = ""
    version: str = ""
    author: str = ""
    description: str = ""
    page: str = PATCHES_PAGE
    ips_url: str = ""
    file_name: str = ""
    base_crc: int | None = None     # CRC32 of the clean dump it was made for
    base_size: int | None = None
    target_crc: int | None = None   # CRC32 of the result, when the site gives it

    @property
    def mark(self) -> str:
        return f"{self.version}|{self.ips_url}"

    @property
    def save_key(self) -> str:
        """The name a patched game's OWN save goes by (ngpc_patches.save_path).

        Stable across a new version of the same patch (French 1.0 -> 1.1 keeps the
        player's game), different between two patches of one game (the French and
        the debug build of Infinity Cure must not share a save)."""
        if self.kind == "scores":
            return "scores"
        lang = re.sub(r"[^a-z0-9]+", "-", self.language.lower()).strip("-")[:16] or "patch"
        ver = self.version.strip().lower()
        if ver and not re.fullmatch(r"v?\d+(\.\d+)*", ver):
            lang += "-" + re.sub(r"[^a-z0-9]+", "-", ver).strip("-")[:16]
        return lang

    @property
    def label(self) -> str:
        """Short tag for a file name or a card: 'French 1.0', 'Leaderboard'."""
        if self.kind == "scores":
            return "Leaderboard"
        return " ".join(x for x in (self.language, self.version) if x) or "Patch"


# ---- parsing the site's data (pure, testable) -----------------------------------------
_PATH = re.compile(r"/(?:[A-Za-z0-9_-]+/)*(?:\?g=[A-Za-z0-9_-]{1,48})?")


def _path_ok(path: str) -> bool:
    return bool(_PATH.fullmatch(path)) and host_ok(SITE + path, LINK_HOSTS)


def site_path(slug: str, fields: dict) -> str:
    """Where the site itself sends a game's tile (games/index.html and index.html,
    buildTile, read 2026-12-17):
      * a single-player game (section "solo") opens /games/about/?g=<slug>, unless its
        leaderboardPath points somewhere else on purpose (a /play/solo/ path is an old
        form value and means "the about page" too);
      * every other game opens its leaderboardPath, or /<slug>/ when there is none.
    A path that is not a plain site path is ignored (somebody else's data)."""
    stored = fields.get("leaderboardPath")
    stored = stored if isinstance(stored, str) and _path_ok(stored) else ""
    if fields.get("section") == "solo":
        if not stored or stored.startswith("/play/solo/"):
            return f"/games/about/?g={slug}"
        return stored
    return stored or f"/{slug}/"


def apply_site_paths(games: list[Game], docs: list[tuple[str, dict]]) -> None:
    """Give each catalogue game the page the site's `games` collection names for it."""
    by_slug = dict(docs)
    for g in games:
        if g.slug in by_slug:
            g.path = site_path(g.slug, by_slug[g.slug])


def parse_catalog(doc) -> list[Game]:
    """`catalog.json` -> the games their authors listed. Anything malformed is dropped,
    one entry at a time: one bad row must not blank the page."""
    out: list[Game] = []
    if not isinstance(doc, dict) or not isinstance(doc.get("games"), list):
        raise ValueError("catalog.json: no game list")
    for g in doc["games"]:
        if not isinstance(g, dict):
            continue
        slug = str(g.get("slug") or "")
        if not _SLUG.fullmatch(slug) or g.get("store_allowed") is False:
            continue
        name = _text(g.get("name"), 80)
        if not name:
            continue
        shots = [u for u in (g.get("screenshots") or []) if isinstance(u, str) and host_ok(u)]
        icon = g.get("icon_url")
        if not shots and isinstance(icon, str) and host_ok(icon):
            shots = [icon]
        try:
            rev = int(g.get("rom_rev") or 0)
        except (TypeError, ValueError):
            rev = 0
        out.append(Game(slug=slug, name=name, author=_text(g.get("author"), 60),
                        version=_text(g.get("version"), 20), rom_rev=rev,
                        blurb=_text(g.get("blurb"), 160), description=_text(g.get("description")),
                        added=_text(g.get("added"), 10), images=shots[:2]))
    out.sort(key=lambda g: g.name.casefold())
    return out


def _fs_value(v: dict):
    kind, x = next(iter(v.items()))
    if kind == "mapValue":
        return {k: _fs_value(i) for k, i in x.get("fields", {}).items()}
    if kind == "arrayValue":
        return [_fs_value(i) for i in x.get("values", [])]
    if kind == "integerValue":
        return int(x)
    if kind == "nullValue":
        return None
    return x


def fs_documents(doc) -> list[tuple[str, dict]]:
    """A Firestore REST list -> [(document id, plain fields)]."""
    out = []
    for d in (doc or {}).get("documents", []) or []:
        try:
            out.append((d["name"].rsplit("/", 1)[1],
                        {k: _fs_value(v) for k, v in d.get("fields", {}).items()}))
        except (KeyError, StopIteration, AttributeError):
            continue
    return out


def _crc(v) -> int | None:
    try:
        n = int(str(v).strip(), 16)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 0xFFFFFFFF else None


def parse_translations(docs: list[tuple[str, dict]]) -> list[Patch]:
    out = []
    for pid, f in docs:
        url = str(f.get("url") or "")
        title = _text(f.get("gameTitle"), 80)
        if not title or not host_ok(url) or not _SLUG.fullmatch(pid):
            continue
        out.append(Patch(id=pid, kind="translation", game=title,
                         language=_text(f.get("language"), 24),
                         version=_text(f.get("version"), 20),
                         author=_text(f.get("author") or f.get("username"), 60),
                         description=_text(f.get("description")),
                         ips_url=url, file_name=_text(f.get("fileName"), 120),
                         base_crc=_crc(f.get("baseCrc32"))))
    return out


def leaderboard_candidates(docs: list[tuple[str, dict]]) -> list[tuple[str, str]]:
    """[(slug, name)] of the site's entries that LOOK like a retail game with a
    leaderboard patch: listed (not hidden, inactive or coming soon) and no ROM hosted.
    Only a candidate: `parse_patcher_page` decides."""
    out = []
    for slug, f in docs:
        vis = f.get("visibility") or ("hidden" if f.get("active") is False else "active")
        if vis in ("hidden", "inactive") or f.get("devStatus") == "coming-soon":
            continue
        if f.get("romFileName") or not _SLUG.fullmatch(slug):
            continue
        name = _text(f.get("name"), 80)
        if name:
            out.append((slug, name))
    return out


_SRC = re.compile(r"SRC_SIZE\s*=\s*(\d+)\s*,\s*SRC_CRC\s*=\s*0x([0-9A-Fa-f]{1,8})")
_VAR = re.compile(r"ips\s*:\s*'(/[^']+\.ips)'\s*,\s*size\s*:\s*(\d+)\s*,\s*crc\s*:\s*0x([0-9A-Fa-f]{1,8})"
                  r"(?:\s*,\s*name\s*:\s*'([^']*)')?")


def parse_patcher_page(slug: str, name: str, html: str) -> Patch | None:
    """The in-browser patcher at /<slug>/patch/ -> the patch it applies, or None when
    the page has no patcher (then the entry is not a patch, and is not shown)."""
    src = _SRC.search(html)
    var = _VAR.search(html)
    if not src or not var:
        return None
    url = SITE + var.group(1)
    if not host_ok(url):
        return None
    author = ""
    m = re.search(r"Leaderboard patch by\s*<a[^>]*>@?([^<]{1,40})</a>", html)
    if m:
        author = _text(m.group(1), 40)
    m = re.search(r'class="(?:mono|hint)"[^>]*>\s*What you get\s*:?\s*</?[^>]*>?([^<]{0,300})', html)
    desc = _text(m.group(1)) if m else ""
    return Patch(id=f"lb-{slug}", kind="scores", game=name, language="", version="",
                 author=author, description=desc, page=f"{SITE}/{slug}/patch/",
                 ips_url=url, file_name=var.group(1).rsplit("/", 1)[1],
                 base_crc=int(src.group(2), 16), base_size=int(src.group(1)),
                 target_crc=int(var.group(3), 16))


# ---- the network --------------------------------------------------------------------
NO_NET_ENV = "NGPCRAFT_NO_CATALOGUE_NET"     # set by the test suite: never online


def _fetch(url: str, limit: int, timeout: float = 10.0) -> bytes:
    import urllib.request
    if os.environ.get(NO_NET_ENV):
        raise OSError(f"catalogue network disabled ({NO_NET_ENV})")
    if not host_ok(url):
        raise ValueError(f"refusing to fetch {url}")
    from ngpc_update import current_version
    req = urllib.request.Request(url, headers={
        "User-Agent": f"NgpCraftEmulator/{current_version()}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{url}: larger than {limit} bytes")
    return data


def fetch_games(fetch=_fetch) -> list[Game]:
    games = parse_catalog(json.loads(fetch(CATALOG_URL, MAX_JSON).decode("utf-8")))
    try:
        doc = json.loads(fetch(FIRESTORE + "games?pageSize=300", MAX_JSON).decode("utf-8"))
        apply_site_paths(games, fs_documents(doc))
    except Exception:  # noqa: BLE001 -- no collection: /<slug>/, right for leaderboard games
        pass
    return games


def fetch_patch(patch: Patch, fetch=_fetch) -> bytes:
    """The patch file itself (IPS or BPS), from the site's own storage."""
    data = fetch(patch.ips_url, MAX_PATCH)
    if not (data.startswith(b"PATCH") or data.startswith(b"BPS1")):
        raise ValueError(f"{patch.ips_url}: not an IPS or BPS patch")
    return data


def fetch_patches(fetch=_fetch) -> list[Patch]:
    """Both families. A family that fails is left out rather than failing the other:
    the translations live in one place, the leaderboard patches in another."""
    patches: list[Patch] = []
    errors = []
    try:
        doc = json.loads(fetch(FIRESTORE + "patches?pageSize=300", MAX_JSON).decode("utf-8"))
        patches += parse_translations(fs_documents(doc))
    except Exception as exc:  # noqa: BLE001
        errors.append(exc)
    try:
        doc = json.loads(fetch(FIRESTORE + "games?pageSize=300", MAX_JSON).decode("utf-8"))
        for slug, name in leaderboard_candidates(fs_documents(doc)):
            try:
                html = fetch(f"{SITE}/{slug}/patch/", MAX_PAGE).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 -- no patcher page: not a patch
                continue
            p = parse_patcher_page(slug, name, html)
            if p is not None:
                patches.append(p)
    except Exception as exc:  # noqa: BLE001
        errors.append(exc)
    if errors and not patches:
        raise errors[0]
    patches.sort(key=lambda p: (p.game.casefold(), p.kind, p.language, p.version))
    return patches


# ---- what is kept on disk -------------------------------------------------------------
class Store:
    """`<data>/catalogue/`: the last lists fetched, their images, and what was seen."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.images = self.root / "images"

    # the lists
    def _list_path(self) -> Path:
        return self.root / "lists.json"

    def load(self) -> tuple[list[Game], list[Patch], float]:
        try:
            doc = json.loads(self._list_path().read_text("utf-8"))
            games = [Game(**g) for g in doc.get("games", [])]
            patches = [Patch(**p) for p in doc.get("patches", [])]
            return games, patches, float(doc.get("fetched", 0))
        except (OSError, ValueError, TypeError):
            return [], [], 0.0

    def save(self, games: list[Game] | None, patches: list[Patch] | None) -> None:
        old_g, old_p, _ = self.load()
        doc = {"fetched": time.time(),
               "games": [asdict(g) for g in (games if games is not None else old_g)],
               "patches": [asdict(p) for p in (patches if patches is not None else old_p)]}
        _write_atomic(self._list_path(), json.dumps(doc, indent=1).encode("utf-8"))

    # NEW / UPDATED
    def _seen_path(self) -> Path:
        return self.root / "seen.json"

    def seen(self) -> dict | None:
        try:
            return json.loads(self._seen_path().read_text("utf-8"))
        except (OSError, ValueError):
            return None

    def marks(self, games: list[Game], patches: list[Patch]) -> dict[str, str]:
        """{"g:<slug>"/"p:<id>": "new"|"updated"} for what the player has not seen.

        The very first list is the baseline: everything on it is simply "there",
        not new -- otherwise switching the catalogue on would flag the whole site."""
        seen = self.seen()
        if seen is None:
            self.mark_seen(games, patches)
            return {}
        out = {}
        for key, mark in ([(f"g:{g.slug}", g.mark) for g in games] +
                          [(f"p:{p.id}", p.mark) for p in patches]):
            if key not in seen:
                out[key] = "new"
            elif seen[key] != mark:
                out[key] = "updated"
        return out

    def mark_seen(self, games: list[Game], patches: list[Patch]) -> None:
        seen = self.seen() or {}
        seen.update({f"g:{g.slug}": g.mark for g in games})
        seen.update({f"p:{p.id}": p.mark for p in patches})
        self.root.mkdir(parents=True, exist_ok=True)
        _write_atomic(self._seen_path(), json.dumps(seen, indent=1).encode("utf-8"))

    # images
    def image_path(self, url: str) -> Path:
        return self.images / (hashlib.sha1(url.encode("utf-8")).hexdigest()[:20] + ".img")

    def fetch_image(self, url: str, fetch=_fetch) -> Path:
        p = self.image_path(url)
        if p.is_file():
            return p
        data = fetch(url, MAX_IMAGE)
        if not (data.startswith(b"\x89PNG\r\n\x1a\n") or data[:6] in (b"GIF87a", b"GIF89a")):
            raise ValueError(f"{url}: not a PNG or GIF")
        self.images.mkdir(parents=True, exist_ok=True)
        _write_atomic(p, data)
        return p


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def default_store() -> Store:
    import ngpc_paths
    return Store(ngpc_paths.data_root() / "catalogue")
