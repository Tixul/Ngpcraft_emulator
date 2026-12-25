"""Rewinding must SHOW the past, not only restore it.

A state holds the console's memory, not the image, so the desktop used to go back
correctly behind a frozen picture: you saw where you had landed only after letting go
of the key. Every way of moving in the history is checked against the picture that was
really on screen at that frame.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

import ngpc_shell  # noqa: E402
import ngpc_video  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
BIOS = REPO / "bios.bin"
ROM = REPO / "tests" / "roms" / "link_probe.ngc"
FRAMES = 200                      # the BIOS intro: something moves on most frames


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_history_frame_is_its_state_and_gives_its_picture_back():
    pic = bytes(range(256)) * (ngpc_shell.SCREEN_W * ngpc_shell.SCREEN_H * 2 // 256)
    f = ngpc_shell._RewindFrame(b"state", pic)
    assert f == b"state" and len(f) == 5, "restoring a frame reads it as a plain state"
    got = f.picture()
    assert len(got) == ngpc_shell.SCREEN_W * ngpc_shell.SCREEN_H
    assert got[:2] == [0x0100, 0x0302], "little-endian, like the core"


def test_the_lighter_settings_share_pictures_or_keep_none():
    from collections import deque
    from types import SimpleNamespace

    reads: list = []

    def fb():
        reads.append(1)
        return bytes([len(reads)]) * (ngpc_shell.SCREEN_W * ngpc_shell.SCREEN_H * 2)

    def run(every):
        reads.clear()
        page = SimpleNamespace(_rewind=deque(maxlen=100), _rw_pic_every=every, _rw_pic_count=0,
                               _capture_state=lambda: b"s",
                               machine=SimpleNamespace(framebuffer_bytes=fb))
        for _ in range(16):
            page._rewind.append(ngpc_shell.PlayPage._capture_rewind(page))
        return page._rewind

    ring = run(1)
    assert len(reads) == 16
    ring = run(4)
    assert 4 <= len(reads) <= 5, "one picture in four"
    assert all(f.picture() for f in ring)
    assert len({id(f._picture) for f in ring}) == len(reads), "the others share it"
    ring = run(0)
    assert reads == [] and all(f.picture() is None for f in ring)


def test_the_setting_is_offered_saved_and_defaults_to_full(app):
    import ngpc_settings as cfg

    s = cfg.make_settings()
    s.remove("debug/rewind_picture")
    assert cfg.rewind_picture(s) == 1
    s.setValue("debug/rewind_picture", "nonsense")
    assert cfg.rewind_picture(s) == 1
    s.remove("debug/rewind_picture")
    sh = ngpc_shell.Shell()
    try:
        combo = next(c for c in sh.findChildren(ngpc_shell.QComboBox)
                     if [c.itemData(i) for i in range(c.count())] == ["1", "4", "0"])
        assert all(combo.itemText(i) for i in range(3))
        combo.setCurrentIndex(2)
        assert cfg.rewind_picture(sh._settings) == 0
        sh.play.apply_settings()                  # what a change does while a game runs
        assert sh.play._rw_pic_every == 0
    finally:
        combo.setCurrentIndex(0)
        sh.close()


@pytest.mark.skipif(not (BIOS.exists() and ROM.exists()),
                    reason="needs the retail bios.bin (gitignored) and the probe ROM")
def test_every_way_back_shows_the_picture_of_that_frame(app, monkeypatch):
    shown: list = []
    real = ngpc_video.render_pixmap

    def spy(fb, *a, **k):
        shown.append(list(fb))
        return real(fb, *a, **k)

    monkeypatch.setattr(ngpc_video, "render_pixmap", spy)
    sh = ngpc_shell.Shell()
    play = sh.play
    try:
        sh._settings.setValue("paths/bios", str(BIOS))
        sh._settings.setValue("general/real_bios", True)
        play._frames_due = lambda: 1
        play.start(ROM)
        seen = []
        for _ in range(FRAMES):
            play._tick()
            seen.append(shown[-1])
        assert len(play._rewind) == FRAMES
        assert len({tuple(p) for p in seen}) > 20, "the scene must move to prove anything"

        # held key: every step on the way back, not just the landing
        play.start_rewind()
        steps = 0
        while len(play._rewind) > 60:
            before = len(play._rewind)
            play._tick()
            if len(play._rewind) != before:
                steps += 1
                assert shown[-1] == seen[len(play._rewind) - 1]
        assert steps > 20
        play.stop_rewind()

        # one frame at a time, then back toward the present, then dragging the strip
        tip = len(play._rewind) - 1
        play.step_back(); play.step_back()
        assert shown[-1] == seen[tip - 2]
        play.step_forward()
        assert shown[-1] == seen[tip - 1]
        play._scrub_to(10)
        assert shown[-1] == seen[10]
        play._blit()                                  # a resize while looking at the past
        assert shown[-1] == seen[10]

        # letting go: live again, and the replayed frame is the one that followed
        play.paused = False
        play._tick()
        assert play._past is None
        assert shown[-1] == play.machine.framebuffer() == seen[11]
    finally:
        play.stop()
        sh.close()
