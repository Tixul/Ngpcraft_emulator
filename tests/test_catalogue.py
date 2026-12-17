"""The online catalogue (ngpc_catalogue) and installed patches (ngpc_patches).

What is pinned:
  * the site's lists are read the way the site publishes them, and an entry the
    author did not allow (`store_allowed: false`) is never shown;
  * a retail game is a PATCH only when its page has a patcher, and the patcher's
    numbers (source CRC, result CRC) are what the emulator checks;
  * a played ROM -- its save written inside it -- is still recognised as the clean
    dump a patch was made for, and the patch is applied to that clean dump;
  * a patched game NEVER shares the original's save: its own file, and the original
    save is only read (the leak this replaced: play patched, then unpatched, and the
    original game got the patched game's save, and wrote it into its .ngc);
  * nothing goes online before the player said yes, and the Internet question
    pre-ticks nothing for a new player.
Everything here runs offline: the suite sets NGPCRAFT_NO_CATALOGUE_NET (root conftest).
"""

from __future__ import annotations

import json
import os
import random
import zlib
from pathlib import Path

import pytest

import ngpc_catalogue as cat
import ngpc_patches as pt
from core import flash_file, rom_loader, softpatch


# ---- helpers -------------------------------------------------------------------------
def _ips(*records: tuple[int, bytes]) -> bytes:
    out = b"PATCH"
    for off, data in records:
        out += off.to_bytes(3, "big") + len(data).to_bytes(2, "big") + data
    return out + b"EOF"


def _clean_rom(n: int = 0x80000, seed: int = 7) -> bytes:
    rnd = random.Random(seed)
    img = bytearray(rnd.getrandbits(8) for _ in range(n - 0x10000))
    img += b"\xFF" * 0x10000          # the save blocks of a fresh cartridge are erased
    return bytes(img)


def _played(clean: bytes) -> bytes:
    """The same cartridge after the game saved: data in its 32 KiB save block."""
    img = bytearray(clean)
    top = len(clean) - 0x10000
    img[top:top + 16] = b"SAVE-OF-THE-GAME"
    return bytes(img)


def _patch(**kw) -> cat.Patch:
    base = dict(id="p1", kind="translation", game="Some Game", language="French",
                version="1.0", author="Tixul", ips_url="https://firebasestorage.googleapis.com/x.ips")
    base.update(kw)
    return cat.Patch(**base)


# ---- the site's lists ----------------------------------------------------------------
def test_catalog_keeps_only_what_the_author_allowed():
    doc = {"rev": 9, "games": [
        {"slug": "tetris", "name": "Tetris", "author": "A", "rom_rev": 3,
         "screenshots": ["https://firebasestorage.googleapis.com/a.png",
                         "https://evil.example.com/b.png"]},
        {"slug": "hidden", "name": "Hidden", "store_allowed": False},
        {"slug": "../etc", "name": "Bad slug"},
        "not a dict",
        {"slug": "noname"},
    ]}
    games = cat.parse_catalog(doc)
    assert [g.slug for g in games] == ["tetris"]
    g = games[0]
    assert g.images == ["https://firebasestorage.googleapis.com/a.png"]   # other hosts dropped
    assert g.page == "https://www.ngpc-dev.com/tetris/"   # a leaderboard game: its own page
    assert g.mark == "3"


def test_game_links_go_where_the_site_s_own_tiles_go():
    # Reported 17/12: every card opened /games/about/?g=<slug>, an empty page for the
    # catalogue's games (all leaderboard games, page /<slug>/). Rule read on the site.
    assert cat.site_path("bw", {"leaderboardPath": "/bw/"}) == "/bw/"
    assert cat.site_path("bw", {}) == "/bw/"
    assert cat.site_path("ov", {"leaderboardPath": "/overrev/"}) == "/overrev/"
    assert cat.site_path("pz", {"section": "solo"}) == "/games/about/?g=pz"
    assert cat.site_path("pz", {"section": "solo", "leaderboardPath": "/play/solo/pz/"}) \
        == "/games/about/?g=pz"
    assert cat.site_path("qr", {"section": "solo", "leaderboardPath": "/qr/"}) == "/qr/"
    for bad in ("https://evil.example.com/", "//evil.example.com/", "/a/../b/", 3):
        assert cat.site_path("x", {"leaderboardPath": bad}) == "/x/"
    games = cat.parse_catalog({"games": [{"slug": "bw", "name": "Neo Bowling"},
                                          {"slug": "pz", "name": "Puzzle"}]})
    cat.apply_site_paths(games, [("pz", {"section": "solo"}), ("zz", {})])
    assert [g.page for g in games] == ["https://www.ngpc-dev.com/bw/",
                                       "https://www.ngpc-dev.com/games/about/?g=pz"]


def test_fetch_games_without_the_collection_still_links_the_game_page():
    def fetch(url, limit):
        if url == cat.CATALOG_URL:
            return b'{"games": [{"slug": "tt", "name": "Tetris"}]}'
        raise OSError("offline")
    assert [g.page for g in cat.fetch_games(fetch)] == ["https://www.ngpc-dev.com/tt/"]


def test_catalog_without_a_game_list_is_an_error_not_an_empty_page():
    with pytest.raises(ValueError):
        cat.parse_catalog({"rev": 1})


def _fs(doc_id: str, **fields) -> dict:
    def v(x):
        if isinstance(x, bool):
            return {"booleanValue": x}
        if isinstance(x, int):
            return {"integerValue": str(x)}
        return {"stringValue": x}
    return {"name": f"projects/p/databases/(default)/documents/c/{doc_id}",
            "fields": {k: v(x) for k, x in fields.items()}}


def test_translations_from_firestore():
    doc = {"documents": [
        _fs("abc123", gameTitle="Faselei!", language="French", version="1.0",
            author="Tixul", baseCrc32="1A2B3C4D",
            url="https://firebasestorage.googleapis.com/v0/b/x/o/f.ips"),
        _fs("evil", gameTitle="X", url="https://evil.example.com/f.ips"),
    ]}
    patches = cat.parse_translations(cat.fs_documents(doc))
    assert [p.id for p in patches] == ["abc123"]
    p = patches[0]
    assert (p.kind, p.base_crc, p.label, p.save_key) == ("translation", 0x1A2B3C4D, "French 1.0", "french")


def test_a_new_version_keeps_the_save_two_patches_do_not_share_one():
    assert _patch(version="1.0").save_key == _patch(version="v1.1").save_key == "french"
    assert _patch(version="DEB v1.0").save_key != _patch(version="1.0").save_key
    assert _patch(kind="scores").save_key == "scores"


def test_leaderboard_candidates_are_listed_games_with_no_hosted_rom():
    docs = cat.fs_documents({"documents": [
        _fs("pacman", name="Pac-Man"),
        _fs("tetris", name="Tetris", romFileName="tetris.ngc"),     # homebrew: has its ROM
        _fs("sonic", name="Sonic", visibility="inactive"),
        _fs("soon", name="Soon", devStatus="coming-soon"),
    ]})
    assert cat.leaderboard_candidates(docs) == [("pacman", "Pac-Man")]


PATCHER = """<script>
const SRC_SIZE = 2097152, SRC_CRC = 0x9A2B1C3D;
const VARIANTS = { lb: {ips:'/pm/pacman_lb.ips', size:2097152, crc:0x11223344, name:'Pac-Man LB'} };
</script><p>Leaderboard patch by <a href="#">@HardHat</a></p>"""


def test_a_page_with_a_patcher_is_a_patch_and_gives_both_crcs():
    p = cat.parse_patcher_page("pacman", "Pac-Man", PATCHER)
    assert p is not None
    assert (p.kind, p.base_crc, p.base_size, p.target_crc) == ("scores", 0x9A2B1C3D, 2097152, 0x11223344)
    assert p.ips_url == "https://www.ngpc-dev.com/pm/pacman_lb.ips"
    assert p.author == "HardHat"
    assert p.label == "Leaderboard"


def test_a_page_without_a_patcher_is_not_a_patch():
    assert cat.parse_patcher_page("x", "X", "<html>a game page</html>") is None


def test_fetch_patches_keeps_one_family_when_the_other_fails():
    def fetch(url, limit):
        if "documents/patches" in url:
            raise OSError("down")
        if "documents/games" in url:
            return json.dumps({"documents": [_fs("pacman", name="Pac-Man")]}).encode()
        if url.endswith("/pacman/patch/"):
            return PATCHER.encode()
        raise AssertionError(url)
    patches = cat.fetch_patches(fetch=fetch)
    assert [p.id for p in patches] == ["lb-pacman"]


def test_the_suite_never_goes_online():
    assert os.environ.get(cat.NO_NET_ENV)
    with pytest.raises(OSError):
        cat._fetch(cat.CATALOG_URL, 1000)


def test_fetch_refuses_other_hosts(monkeypatch):
    monkeypatch.delenv(cat.NO_NET_ENV)
    with pytest.raises(ValueError):
        cat._fetch("https://evil.example.com/x", 10)
    with pytest.raises(ValueError):
        cat._fetch("http://www.ngpc-dev.com/catalog.json", 10)     # not https


def test_fetch_patch_refuses_what_is_not_a_patch():
    p = _patch()
    assert cat.fetch_patch(p, fetch=lambda u, n: b"PATCH" + b"EOF") == b"PATCHEOF"
    with pytest.raises(ValueError):
        cat.fetch_patch(p, fetch=lambda u, n: b"<html>")


# ---- what the player has seen --------------------------------------------------------
def test_first_list_is_the_baseline_then_new_and_updated(tmp_path):
    store = cat.Store(tmp_path)
    g1 = cat.Game(slug="a", name="A", rom_rev=1)
    assert store.marks([g1], []) == {}                 # switching it on flags nothing
    g1b = cat.Game(slug="a", name="A", rom_rev=2)
    g2 = cat.Game(slug="b", name="B")
    p = _patch()
    assert store.marks([g1b, g2], [p]) == {"g:a": "updated", "g:b": "new", "p:p1": "new"}
    store.mark_seen([g1b, g2], [])
    assert store.marks([g1b, g2], [p]) == {"p:p1": "new"}


def test_lists_survive_a_restart(tmp_path):
    store = cat.Store(tmp_path)
    store.save([cat.Game(slug="a", name="A", images=["https://www.ngpc-dev.com/a.png"])],
               [_patch(base_crc=5)])
    games, patches, when = cat.Store(tmp_path).load()
    assert games[0].images == ["https://www.ngpc-dev.com/a.png"]
    assert patches[0].base_crc == 5 and when > 0
    store.save(None, [])                                # one family refreshed, the other kept
    games, patches, _ = store.load()
    assert len(games) == 1 and patches == []


def test_images_must_be_pictures(tmp_path):
    store = cat.Store(tmp_path)
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 10
    path = store.fetch_image("https://www.ngpc-dev.com/a.png", fetch=lambda u, n: png)
    assert path.read_bytes() == png
    with pytest.raises(ValueError):
        store.fetch_image("https://www.ngpc-dev.com/b.png", fetch=lambda u, n: b"<script>")


# ---- recognising the player's ROM ----------------------------------------------------
def test_a_played_rom_is_recognised_as_its_clean_dump():
    clean = _clean_rom()
    played = _played(clean)
    assert zlib.crc32(played) != zlib.crc32(clean)
    assert pt.match(clean, zlib.crc32(clean)).kind == "exact"
    m = pt.match(played, zlib.crc32(clean))
    assert m.kind == "saved" and m.clean == clean
    assert pt.match(played, 0x12345678) is None
    assert zlib.crc32(clean) in pt.clean_candidates(played)


def test_a_save_that_grew_the_file_is_recognised_too():
    clean = _clean_rom(0x80000)
    grown = clean + b"\xFF" * 0x70000 + b"SAVE" + b"\xFF" * (0x10000 - 4)   # to 1 MiB
    m = pt.match(grown, zlib.crc32(clean))
    assert m is not None and m.clean == clean


def test_fingerprints_are_cached_by_file(tmp_path):
    rom = tmp_path / "g.ngc"
    rom.write_bytes(_clean_rom())
    reads = []

    def read(r):
        reads.append(r)
        return Path(r).read_bytes()
    fp = pt.Fingerprints(tmp_path / "fp.json")
    first = fp.crcs(rom, read)
    fp.save()
    again = pt.Fingerprints(tmp_path / "fp.json").crcs(rom, read)
    assert first == again and len(reads) == 1


# ---- installing ----------------------------------------------------------------------
def test_registry_install_activate_uninstall(tmp_path):
    reg = pt.Registry(tmp_path / "patches")
    rom = tmp_path / "Game.ngc"
    p = _patch(base_crc=1, target_crc=2)
    reg.install(rom, p, _ips((0x10, b"FR")), "saved")
    pid, info = reg.active(rom)
    assert pid == "p1" and info["target_crc"] == 2 and info["save_key"] == "french"
    assert reg.patch_bytes(info) == _ips((0x10, b"FR"))
    reg.set_active(rom, None)
    assert reg.active(rom) is None
    reg2 = pt.Registry(tmp_path / "patches")            # persisted
    assert list(reg2.installed(rom)) == ["p1"]
    reg2.set_save_choice(rom, "french", "copy")
    reg2.uninstall(rom, "p1")
    assert reg2.installed(rom) == {}
    assert not (tmp_path / "patches" / info["file"]).exists()
    assert reg2.save_choice(rom, "french") == "copy"    # the player's save decision stays


def test_a_patch_file_shared_by_two_roms_stays_until_the_last_goes(tmp_path):
    reg = pt.Registry(tmp_path)
    a, b = tmp_path / "a.ngc", tmp_path / "b.ngc"
    p = _patch()
    reg.install(a, p, _ips((0, b"x")), "exact")
    reg.install(b, p, _ips((0, b"x")), "exact")
    reg.uninstall(a, p.id)
    assert (tmp_path / reg.installed(b)[p.id]["file"]).exists()


def test_apply_checks_the_result_when_the_site_gives_it():
    clean = _clean_rom()
    patch = _ips((0x100, b"HELLO"))
    out = pt.apply(clean, patch)
    assert out[0x100:0x105] == b"HELLO"
    assert pt.apply(clean, patch, zlib.crc32(out)) == out
    with pytest.raises(softpatch.PatchError):
        pt.apply(clean, patch, zlib.crc32(out) ^ 1)


def test_copy_name_never_overwrites(tmp_path):
    rom = tmp_path / "Faselei!.ngc"
    rom.write_bytes(b"x")
    first = pt.copy_name(rom, "French 1.0")
    assert first.name == "Faselei! [French 1.0].ngc"
    first.write_bytes(b"y")
    assert pt.copy_name(rom, "French 1.0").name == "Faselei! [French 1.0] (2).ngc"
    zipped = pt.copy_name(tmp_path / "Pack.zip" / "Game.ngp", "Leaderboard")
    assert zipped == tmp_path / "Game [Leaderboard].ngp"           # beside the archive


def test_write_copy_puts_the_kept_save_inside(tmp_path):
    clean = _clean_rom()
    played = _played(clean)
    blocks = pt.save_blocks(clean, played)
    out = pt.write_copy(tmp_path / "c.ngc", clean, blocks)
    assert out.read_bytes() == played
    with pytest.raises(FileExistsError):
        pt.write_copy(tmp_path / "c.ngc", clean)


# ---- saves of patched games ----------------------------------------------------------
def test_save_path_is_separate_and_stable(tmp_path):
    orig = tmp_path / "saves" / "Game.flash"
    assert pt.save_path(orig, "french") == tmp_path / "saves" / "Game.french.flash"
    assert pt.save_path(orig, "../../x") == tmp_path / "saves" / "Game.x.flash"


def test_original_save_found_in_the_rom_and_in_its_flash_file(tmp_path):
    clean = _clean_rom()
    orig = tmp_path / "Game.flash"
    assert not pt.original_has_save(clean, clean, orig)
    assert pt.original_has_save(_played(clean), clean, orig)
    flash_file.write(orig, [(flash_file.CART_BASE + 0x70000, b"FILESAVE")])
    assert pt.original_has_save(clean, clean, orig)


def test_snapshot_copies_and_never_touches_the_original(tmp_path):
    clean = _clean_rom()
    played = _played(clean)
    orig = tmp_path / "Game.flash"
    flash_file.write(orig, [(flash_file.CART_BASE + 0x7F000, b"LATER")])
    before = orig.read_bytes()
    dest = tmp_path / "Game.french.flash"
    assert pt.snapshot_original_save(played, clean, orig, dest)
    assert orig.read_bytes() == before
    got = dict(flash_file.read(dest))
    assert any(b"SAVE-OF-THE-GAME" in d for d in got.values())
    assert any(b"LATER" in d for d in got.values())


# ---- settings: nothing online before the player said yes --------------------------------
qt = pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import ngpc_settings as cfg  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def settings():
    s = cfg.make_settings()     # the root conftest points this at a throwaway .ini
    s.clear()
    yield s
    s.clear()


def test_a_new_player_is_offline_until_asked(settings):
    assert not cfg.net_asked(settings)
    assert not cfg.catalogue_enabled(settings)
    assert not cfg.check_updates(settings)
    settings.setValue("net/catalogue", True)            # not enough without the answer
    assert not cfg.catalogue_enabled(settings)
    settings.setValue("net/asked", True)
    assert cfg.catalogue_enabled(settings)


def test_the_question_pre_ticks_nothing_for_a_new_player(app, settings):
    import ngpc_shell as shell
    dlg = shell.NetConsentDialog(None, settings)
    assert not dlg.updates.isChecked() and not dlg.catalogue.isChecked()
    dlg.reject()
    assert not cfg.net_asked(settings)                  # "Later" answers nothing


def test_an_existing_player_keeps_the_update_check_offered(app, settings):
    import ngpc_shell as shell
    settings.setValue("general/language", "fr")        # someone who used the app before
    dlg = shell.NetConsentDialog(None, settings)
    assert dlg.updates.isChecked() and not dlg.catalogue.isChecked()
    dlg.catalogue.setChecked(True)
    dlg.accept()
    assert cfg.net_asked(settings) and cfg.check_updates(settings)
    assert cfg.catalogue_enabled(settings)


def test_shell_starts_offline_with_both_pages(app, settings):
    import ngpc_shell as shell
    w = shell.Shell()
    try:
        assert w._stack.widget(3) is w.homebrew and w._stack.widget(4) is w.patches
        assert not w.homebrew._enabled and w.homebrew.header.off.isVisibleTo(w.homebrew)
        assert not w._cat_busy                         # nothing was asked of the site
        w._cat_refresh(True)
        assert not w._cat_busy                         # ...and still nothing: not allowed
        w._go(4)
        w._go(3)
        settings.setValue("net/catalogue_tabs", False)
        w._cat_tabs_visible()
        assert not w._nav_home.isVisibleTo(w) and w._stack.currentIndex() == 0
    finally:
        w.close()
        w.deleteLater()


# ---- the launch: a patched game on its own save --------------------------------------
@pytest.fixture()
def saves(tmp_path, monkeypatch):
    import core.native_session as ns
    d = tmp_path / "saves"
    monkeypatch.setattr(ns, "SAVE_DIR", d)
    return d


def _page(settings):
    import ngpc_library as lib
    import ngpc_shell as shell
    return shell.PlayPage(settings, lib.Library(Path(settings.fileName()).parent / "lib.json"))


def _installed(tmp_path, clean: bytes, played: bytes):
    rom = tmp_path / "Game.ngc"
    rom.write_bytes(played)
    reg = pt.default_registry()                        # the conftest sandbox
    reg.install(rom, _patch(base_crc=zlib.crc32(clean)), _ips((0x100, b"BONJOUR")), "saved")
    return rom, reg


@pytest.mark.parametrize("policy", ["new", "copy"])
def test_a_patched_game_never_uses_the_original_save(app, settings, saves, tmp_path, policy):
    import core.native_session as ns
    clean = _clean_rom()
    played = _played(clean)
    rom, reg = _installed(tmp_path, clean, played)
    orig = ns.default_save_path(rom)
    flash_file.write(orig, [(flash_file.CART_BASE + 0x7F000, b"ORIGINAL")])
    before = orig.read_bytes()
    settings.setValue("patches/save_policy", policy)
    page = _page(settings)
    page._rom_path = rom
    image, read_only, save_path, note = page._apply_patch(rom_loader.load(rom))
    # patched, on the CLEAN dump: the original's in-ROM save is not carried in the image
    assert image == pt.apply(clean, _ips((0x100, b"BONJOUR")))
    assert read_only
    assert save_path == saves / "Game.french.flash" and save_path != orig
    assert orig.read_bytes() == before and rom.read_bytes() == played
    assert save_path.exists() == (policy == "copy")
    assert pt.default_registry().save_choice(rom, "french") == policy
    assert note is not None


def test_the_original_game_does_not_get_the_patched_save_back(app, settings, saves, tmp_path):
    """The leak: patched save written, patch switched off, the original launched."""
    import core.native_session as ns
    clean = _clean_rom()
    rom, reg = _installed(tmp_path, clean, clean)
    page = _page(settings)
    page._rom_path = rom
    _, _, sp, _ = page._apply_patch(rom_loader.load(rom))
    flash_file.write(sp, [(flash_file.CART_BASE + 0x70000, b"PATCHED-GAME-SAVE")])
    reg.set_active(rom, None)
    image, read_only, save_path, note = page._apply_patch(rom_loader.load(rom))
    assert image == clean and save_path is None and note is None
    assert not ns.default_save_path(rom).exists()      # the original's file: untouched


def test_a_patch_beside_the_rom_also_gets_its_own_save(app, settings, saves, tmp_path):
    clean = _clean_rom()
    rom = tmp_path / "Game.ngc"
    rom.write_bytes(clean)
    rom.with_suffix(".ips").write_bytes(_ips((0x100, b"HI")))
    page = _page(settings)
    page._rom_path = rom
    image, read_only, save_path, note = page._apply_patch(rom_loader.load(rom, softpatch=True))
    assert image[0x100:0x102] == b"HI" and read_only
    assert save_path == saves / "Game.patch.flash"


def test_a_patch_that_does_not_fit_starts_the_original(app, settings, saves, tmp_path):
    clean = _clean_rom()
    rom = tmp_path / "Game.ngc"
    rom.write_bytes(clean)
    reg = pt.default_registry()
    reg.install(rom, _patch(base_crc=zlib.crc32(clean), target_crc=1), _ips((0x100, b"X")), "exact")
    page = _page(settings)
    page._rom_path = rom
    image, read_only, save_path, note = page._apply_patch(rom_loader.load(rom))
    assert image == clean and save_path is None and not read_only
    assert note is not None


def test_two_registries_never_write_each_other_away(tmp_path):
    """The shell keeps one for the Patches page; each launch opens its own."""
    page_side, launch_side = pt.Registry(tmp_path), pt.Registry(tmp_path)
    rom = tmp_path / "g.ngc"
    page_side.install(rom, _patch(), _ips((0, b"x")), "exact")
    launch_side.set_save_choice(rom, "french", "copy")
    page_side.install(rom, _patch(id="p2", language="German"), _ips((0, b"y")), "exact")
    fresh = pt.Registry(tmp_path)
    assert fresh.save_choice(rom, "french") == "copy"
    assert set(fresh.installed(rom)) == {"p1", "p2"}


def test_a_damaged_registry_is_kept_aside_not_emptied(tmp_path):
    (tmp_path / "registry.json").write_text("{not json")
    reg = pt.Registry(tmp_path)
    assert reg.installed(tmp_path / "g.ngc") == {}
    assert list(tmp_path.glob("registry.damaged-*.json"))
