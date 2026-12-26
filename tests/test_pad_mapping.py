"""Controller remapping (issue #36): tokens -> mapping -> console buttons and
emulator functions, the settings that store it, and the capture field."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QSettings, Qt  # noqa: E402
from PyQt6.QtGui import QKeyEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import ngpc_input as ni  # noqa: E402
import ngpc_settings as cfg  # noqa: E402
import ngpc_shell as shell  # noqa: E402


class FakePad(ni._Pad):
    available = connected = True

    def __init__(self, family=ni.STD):
        super().__init__()
        self.family = family
        self.down: set[str] = set()

    def _read(self):
        return set(self.down)

    def press(self, *tokens) -> int:
        self.down = set(tokens)
        return self.poll()


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def s(tmp_path):
    return QSettings(str(tmp_path / "t.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def pad(monkeypatch):
    p = FakePad()
    monkeypatch.setattr(ni, "make_pad", lambda index=0: p)
    return p


# --- the mapping itself ---------------------------------------------------
@pytest.mark.parametrize("token,bit", [
    ("a", ni.A), ("x", ni.A), ("b", ni.B), ("y", ni.B), ("start", ni.OPTION),
    ("back", ni.OPTION), ("up", ni.UP), ("ls_up", ni.UP), ("ls_down", ni.DOWN),
    ("ls_left", ni.LEFT), ("ls_right", ni.RIGHT), ("lb", 0), ("rt", 0), ("rs_up", 0)])
def test_the_default_layout_is_the_historical_one(token, bit):
    p = FakePad()
    assert p.press(token) == bit
    assert not p.actions, "no emulator function is on the pad until someone puts it there"


def test_opposite_directions_cancel():
    assert FakePad().press("left", "ls_right", "a") == ni.A


def test_labels_agree_with_the_settings_module():
    assert ni._LABEL_BITS == dict(cfg.JOYPAD_BUTTONS)
    assert set(ni.PAD_HOTKEYS) <= set(cfg.DEFAULT_HOTKEYS)


def test_rebinding_moves_the_control_and_survives_a_reload(s):
    cfg.bind_pad(s, 1, ni.STD, "A", "b")
    cfg.bind_pad(s, 1, ni.STD, "rewind", "lt")
    s.sync()
    p = FakePad()
    p.set_maps(cfg.pad_maps(QSettings(s.fileName(), QSettings.Format.IniFormat), 1))
    assert p.press("b") == ni.A, "B was taken from console B, not shared with it"
    assert p.press("y") == ni.B, "console B keeps its other button"
    assert p.press("a") == 0
    assert p.press("lt") == 0 and p.actions == {"rewind"}


def test_players_and_families_are_independent_and_reset(s):
    cfg.bind_pad(s, 1, ni.STD, "A", "rb")
    assert cfg.pad_map(s, 2, ni.STD) == ni.default_map(ni.STD)
    assert cfg.pad_map(s, 1, ni.RAW) == ni.default_map(ni.RAW)
    cfg.bind_pad(s, 1, ni.STD, "A", "")
    assert cfg.pad_map(s, 1, ni.STD)["A"] == (), "unassigned is not 'default'"
    cfg.reset_pad_map(s, 1, ni.STD)
    assert cfg.pad_map(s, 1, ni.STD) == ni.default_map(ni.STD)


def test_every_default_token_has_a_readable_name():
    for fam in ni.FAMILIES:
        for toks in ni.default_map(fam).values():
            for tok in toks:
                assert ni.token_name(tok) and "_" not in ni.token_name(tok)


# --- the capture field ----------------------------------------------------
def test_capture_ignores_what_was_already_down(app):
    btn = cfg.PadCaptureButton()
    got = []
    btn.captured.connect(got.append)
    btn._begin()
    btn.feed(frozenset({"axis2-"}))         # a trigger resting at full deflection
    btn.feed(frozenset({"axis2-"}))
    assert not got
    btn.feed(frozenset({"axis2-", "btn4"}))
    assert got == ["btn4"] and not btn.grabbing


def test_capture_escape_cancels_and_delete_clears(app):
    btn = cfg.PadCaptureButton()
    got = []
    btn.captured.connect(got.append)

    def key(k):
        btn.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, int(k),
                                    Qt.KeyboardModifier.NoModifier))
    btn._begin(); key(Qt.Key.Key_Escape)
    assert not btn.grabbing and got == []
    btn._begin(); key(Qt.Key.Key_Delete)
    assert got == [""]


def test_settings_page_binds_for_the_selected_player(app, pad):
    st = cfg.make_settings()
    st.clear()
    try:
        page = shell.SettingsPage(st)
        page._player_sel.setCurrentIndex(1)
        btn = page._padbtns["load"]
        btn.click()
        page._feed_pad_capture()
        pad.down = {"rb"}
        page._feed_pad_capture()
        assert btn.text() == "RB"
        assert cfg.pad_map(st, 2, ni.STD)["load"] == ("rb",)
        assert cfg.pad_map(st, 1, ni.STD)["load"] == ()
        page._pad_restore.click()
        assert btn.text() == "—"
    finally:
        st.clear()


def test_the_status_line_watches_the_selected_players_pad(app, monkeypatch):
    asked = []
    monkeypatch.setattr(ni, "make_pad", lambda index=0: asked.append(index) or FakePad())
    st = cfg.make_settings()
    st.clear()
    try:
        page = shell.SettingsPage(st)
        assert asked[-1] == 0
        page._player_sel.setCurrentIndex(1)
        assert asked[-1] == 1
        page._pad_idx_spin.setValue(4)
        assert asked[-1] == 3
    finally:
        st.clear()


# --- in the player --------------------------------------------------------
@pytest.fixture
def page(app, pad, monkeypatch):
    st = cfg.make_settings()
    st.clear()
    for action, token in (("rewind", "lt"), ("ff", "rt"), ("save", "lb"), ("load", "rb")):
        cfg.bind_pad(st, 1, ni.STD, action, token)
    pg = shell.PlayPage(st, None)
    pg.apply_settings()
    pg.calls = []
    log = lambda what: lambda: pg.calls.append(what)     # noqa: E731
    monkeypatch.setattr(pg, "_hotkey_actions",
                        lambda: {a: log("+" + a) for a in ni.PAD_HOTKEYS})
    monkeypatch.setattr(pg, "_release_actions",
                        lambda: {a: log("-" + a) for a in cfg.HOLD_HOTKEYS})
    yield pg
    st.clear()


def test_functions_fire_once_per_press_and_holds_end_on_release(page, pad):
    for down in ({"lb"}, {"lb"}, set(), {"rb"}, set(), {"lt"}, {"lt"}, set(), {"rt"}, set()):
        pad.down = down
        page._poll_pad()
    assert page.calls == ["+save", "+load", "+rewind", "-rewind", "+ff", "-ff"]
    assert page._pad_held == 0, "a function button must not reach the console"


def test_disabling_the_pad_mid_hold_ends_the_hold(page, pad):
    pad.down = {"lt"}; page._poll_pad()
    page._pad_on = False; page._poll_pad()
    assert page.calls == ["+rewind", "-rewind"]


def test_the_pause_menu_blocks_presses_but_not_releases(page, pad):
    pad.down = {"lt"}; page._poll_pad()
    page._menu_open = True
    pad.down = {"rb"}; page._poll_pad()
    page._menu_open = False
    page._poll_pad()                        # still down when the menu closes
    assert page.calls == ["+rewind", "-rewind"]
