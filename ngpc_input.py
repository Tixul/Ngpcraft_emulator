"""Gamepad reading and turbo (autofire), both feeding the same joypad mask.

Two features that look unrelated but are the same problem: something other than
a key-down/key-up pair decides what the console sees in its 0xB0 register. So
they live together, behind one call the player makes per frame.

GAMEPAD. SDL2 (through pygame) is the preferred backend; Windows' XInput, read
through ctypes, is the fallback when pygame is absent. With neither, the pad
reports itself unavailable and the shell simply keeps running on the keyboard.
Each backend only says which physical controls are down, as TOKENS; what a token
DOES is the player's mapping, applied in one place (`_Pad.poll`).

TURBO. A held button that the console must see as a rapid press/release train.
That only works if 0xB0 is written EVERY emulated frame -- the shell used to
write it once per timer tick (a batch of frames), which would make an autofire
stutter at the batch rate instead of the rate you asked for.
"""

from __future__ import annotations

import ctypes
import sys
import time

# NGPC joypad bits, mirrored from ngpc_settings.JOYPAD_BUTTONS (kept here as
# plain ints so this module stays importable without Qt).
UP, DOWN, LEFT, RIGHT = 0x01, 0x02, 0x04, 0x08
A, B, OPTION = 0x10, 0x20, 0x40


# --------------------------------------------------------------- gamepad
class _XInputState(ctypes.Structure):
    class _Gamepad(ctypes.Structure):
        _fields_ = [
            ("wButtons", ctypes.c_ushort),
            ("bLeftTrigger", ctypes.c_ubyte),
            ("bRightTrigger", ctypes.c_ubyte),
            ("sThumbLX", ctypes.c_short),
            ("sThumbLY", ctypes.c_short),
            ("sThumbRX", ctypes.c_short),
            ("sThumbRY", ctypes.c_short),
        ]

    _fields_ = [("dwPacketNumber", ctypes.c_uint), ("Gamepad", _Gamepad)]


# ---- what a pad can report, and what it can drive
# A TOKEN names one physical control. There are two families, because the same
# number means different things on each: "std" is a pad SDL (or XInput) knows, so
# its buttons have names; "raw" is one nobody has a mapping for, so all we have
# is button, hat and axis numbers. Each family keeps its own mapping.
STD, RAW = "std", "raw"
FAMILIES = (STD, RAW)

# The emulator functions a pad can drive, on top of the seven console buttons.
# Ids are ngpc_settings' hotkey ids: the shell runs the very same handlers.
PAD_HOTKEYS: tuple[str, ...] = ("rewind", "ff", "save", "load")

_LABEL_BITS = {"Up": UP, "Down": DOWN, "Left": LEFT, "Right": RIGHT,
               "A": A, "B": B, "Option": OPTION}
PAD_ACTIONS: tuple[str, ...] = tuple(_LABEL_BITS) + PAD_HOTKEYS

# The NGPC has two face buttons; a modern pad has four. Map BOTH diagonal pairs so
# either grip works without a settings trip: A/X -> NGPC A, B/Y -> NGPC B. The left
# stick doubles as the d-pad. The emulator functions start UNASSIGNED: a pad that
# suddenly loads a state on a button nobody chose is lost progress.
PAD_DEFAULTS: dict[str, dict[str, tuple[str, ...]]] = {
    STD: {
        "Up": ("up", "ls_up"), "Down": ("down", "ls_down"),
        "Left": ("left", "ls_left"), "Right": ("right", "ls_right"),
        "A": ("a", "x"), "B": ("b", "y"), "Option": ("start", "back"),
    },
    RAW: {
        "Up": ("hat0_up", "axis1-"), "Down": ("hat0_down", "axis1+"),
        "Left": ("hat0_left", "axis0-"), "Right": ("hat0_right", "axis0+"),
        "A": ("btn0", "btn2"), "B": ("btn1", "btn3"),
        "Option": ("btn6", "btn7", "btn9"),
    },
}


def default_map(family: str) -> dict[str, tuple[str, ...]]:
    """{action -> tokens} out of the box, every action present."""
    base = PAD_DEFAULTS[family]
    return {act: base.get(act, ()) for act in PAD_ACTIONS}


_TOKEN_NAMES = {
    "a": "A", "b": "B", "x": "X", "y": "Y", "back": "Back", "start": "Start",
    "guide": "Guide", "lb": "LB", "rb": "RB", "lt": "LT", "rt": "RT",
    "ls": "L3", "rs": "R3", "up": "↑", "down": "↓", "left": "←", "right": "→",
}
_ARROWS = {"up": "↑", "down": "↓", "left": "←", "right": "→"}


def token_name(token: str) -> str:
    """What the settings page prints on a field. Symbols and pad markings only, so
    there is nothing here to translate."""
    if token in _TOKEN_NAMES:
        return _TOKEN_NAMES[token]
    head, _, tail = token.partition("_")
    if tail in _ARROWS:
        head = {"ls": "L", "rs": "R"}.get(head, head.replace("hat", "Hat "))
        return f"{head} {_ARROWS[tail]}"
    if token.startswith("btn"):
        return f"#{int(token[3:]) + 1}" if token[3:].isdigit() else token
    if token.startswith("axis"):
        return f"Axis {token[4:]}"
    return token


# XInput button bits (xinput.h)
_XI_BUTTONS = (
    (0x0001, "up"), (0x0002, "down"), (0x0004, "left"), (0x0008, "right"),
    (0x0010, "start"), (0x0020, "back"), (0x0040, "ls"), (0x0080, "rs"),
    (0x0100, "lb"), (0x0200, "rb"),
    (0x1000, "a"), (0x2000, "b"), (0x4000, "x"), (0x8000, "y"),
)

# Past this much stick deflection a direction counts as pressed. XInput's own
# resting deadzone is 7849; well above it, so a centred stick never drifts into
# a held direction on a worn pad.
_STICK_THRESHOLD = 16000
# Triggers are analog too, resting at 0. A quarter of the travel is a deliberate
# press on a worn spring and still feels like a button.
_TRIGGER_THRESHOLD = 0.25


def _stick(name: str, x: float, y_down: float) -> set[str]:
    """Direction tokens for one stick; `y_down` grows DOWNWARD (SDL's sense)."""
    out = set()
    if x <= -_STICK_THRESHOLD:
        out.add(name + "_left")
    elif x >= _STICK_THRESHOLD:
        out.add(name + "_right")
    if y_down <= -_STICK_THRESHOLD:
        out.add(name + "_up")
    elif y_down >= _STICK_THRESHOLD:
        out.add(name + "_down")
    return out

_DLLS = ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll")

# ⚠️ Querying an EMPTY controller slot is expensive -- XInput goes and looks for
# the device, and the call can cost the better part of a millisecond. Polling an
# unplugged pad at frame rate is a well-known way to lose frames for nothing. So
# a slot that answered "not connected" is only re-probed every few seconds; a
# connected one is free to poll as often as the caller likes.
_RETRY_SECONDS = 2.0


class _Pad:
    """What both backends share: turning pressed tokens into console buttons and
    emulator functions. A backend provides `_read()` and `family`."""

    family = STD

    def __init__(self) -> None:
        self.tokens: frozenset[str] = frozenset()     # controls down at the last poll
        self.actions: frozenset[str] = frozenset()    # PAD_HOTKEYS held at the last poll
        self._maps: dict[str, dict[str, tuple[str, ...]]] = {}
        self.set_maps({})

    def set_maps(self, maps: dict) -> None:
        """{family -> {action -> tokens}}; a family left out keeps its defaults."""
        self._maps = {f: maps.get(f) or default_map(f) for f in FAMILIES}

    def _read(self) -> set[str]:
        raise NotImplementedError

    def poll(self) -> int:
        """Current pad state as an NGPC joypad mask (0 if there is no pad)."""
        self.tokens = frozenset(self._read())
        if not self.tokens:
            self.actions = frozenset()
            return 0
        held = {act for act, toks in self._maps[self.family].items()
                if not self.tokens.isdisjoint(toks)}
        self.actions = frozenset(held.intersection(PAD_HOTKEYS))
        mask = 0
        for act in held:
            mask |= _LABEL_BITS.get(act, 0)
        # Opposite directions at once is electrically impossible on the real
        # d-pad, and games do not all handle it. Stick + d-pad can produce it.
        if mask & LEFT and mask & RIGHT:
            mask &= ~(LEFT | RIGHT)
        if mask & UP and mask & DOWN:
            mask &= ~(UP | DOWN)
        return mask


class XInputPad(_Pad):
    """Polls one XInput controller (0-3, default 0). Safe to call every frame:
    see `_RETRY_SECONDS` for how the disconnected case is kept cheap. Two players
    each get their own pad by constructing with index 0 and 1."""

    def __init__(self, index: int = 0) -> None:
        super().__init__()
        self._index = max(0, min(3, int(index)))
        self._dll = None
        self._connected = False
        self._next_probe = 0.0
        if not sys.platform.startswith("win"):
            return
        for name in _DLLS:
            try:
                self._dll = ctypes.windll.LoadLibrary(name)
                break
            except OSError:
                continue

    @property
    def available(self) -> bool:
        """True when the XInput API itself is usable -- NOT that a pad is plugged
        in. A pad can be connected at any moment, so the poll must keep trying."""
        return self._dll is not None

    @property
    def connected(self) -> bool:
        """Whether the last poll actually saw a controller."""
        return self._connected

    def _read(self) -> set[str]:
        if self._dll is None:
            return set()
        if not self._connected and time.monotonic() < self._next_probe:
            return set()                # still unplugged as far as we know -- see above
        state = _XInputState()
        try:
            # ERROR_SUCCESS(0) = a pad is there; ERROR_DEVICE_NOT_CONNECTED(1167)
            # is the normal answer with nothing plugged in, not a failure.
            ok = self._dll.XInputGetState(self._index, ctypes.byref(state)) == 0
        except OSError:
            ok = False
        self._connected = ok
        if not ok:
            self._next_probe = time.monotonic() + _RETRY_SECONDS
            return set()
        pad = state.Gamepad
        out = {tok for bit, tok in _XI_BUTTONS if pad.wButtons & bit}
        out |= _stick("ls", pad.sThumbLX, -pad.sThumbLY)      # XInput's Y grows UP
        out |= _stick("rs", pad.sThumbRX, -pad.sThumbRY)
        if pad.bLeftTrigger >= 255 * _TRIGGER_THRESHOLD:
            out.add("lt")
        if pad.bRightTrigger >= 255 * _TRIGGER_THRESHOLD:
            out.add("rt")
        return out


# --------------------------------------------------------------- SDL2 pad
# XInput is Windows + Xbox-only. SDL2 (via pygame) is the cross-platform standard
# and, through its GameController mapping database, handles Xbox, PlayStation,
# Nintendo and generic pads on Windows, macOS and Linux alike. So this is the
# PREFERRED backend everywhere (see make_pad); XInput stays as a fallback.
_sdl_state = {"tried": False, "ok": False}


def _sdl_init() -> bool:
    """Initialise SDL's joystick/controller subsystems ONCE, without a window and
    WITHOUT grabbing the audio device (Qt owns audio). Returns True on success."""
    if _sdl_state["tried"]:
        return _sdl_state["ok"]
    _sdl_state["tried"] = True
    try:
        import os
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")   # no window
        os.environ.setdefault("SDL_AUDIODRIVER", "dummy")   # do not take the sound card
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")   # no banner on import
        import pygame
        pygame.display.init()          # the event pump needs a (dummy) video system
        pygame.joystick.init()
        from pygame._sdl2 import controller
        controller.init()
        _sdl_state["ok"] = True
    except Exception:
        _sdl_state["ok"] = False
    return _sdl_state["ok"]


_SDL_BUTTONS = (
    ("up", "DPAD_UP"), ("down", "DPAD_DOWN"), ("left", "DPAD_LEFT"), ("right", "DPAD_RIGHT"),
    ("a", "A"), ("b", "B"), ("x", "X"), ("y", "Y"),
    ("start", "START"), ("back", "BACK"), ("guide", "GUIDE"),
    ("lb", "LEFTSHOULDER"), ("rb", "RIGHTSHOULDER"),
    ("ls", "LEFTSTICK"), ("rs", "RIGHTSTICK"),
)


class SdlPad(_Pad):
    """One SDL game controller (index 0-3), same interface as XInputPad. Works on
    Windows/macOS/Linux and with most controller brands. Falls back to raw
    joystick buttons if a device has no standard controller mapping.

    ⚠️ BETA / NOT YET HARDWARE-VALIDATED: init, detection and graceful no-pad
    fallback are covered by tests, but the default mapping has not been exercised
    on a physical controller. A pad it does not suit can be remapped in Settings.
    See README "Known issues"."""

    def __init__(self, index: int = 0) -> None:
        super().__init__()
        self._index = max(0, int(index))
        self._ok = _sdl_init()
        self._ctrl = None
        self._js = None                # raw-joystick fallback
        self._connected = False
        self._next_probe = 0.0

    @property
    def available(self) -> bool:
        return self._ok

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def family(self) -> str:
        return RAW if self._js is not None else STD

    def _open(self) -> bool:
        import pygame
        from pygame._sdl2 import controller
        try:
            if controller.get_count() > self._index:
                if controller.is_controller(self._index):
                    self._ctrl = controller.Controller(self._index)
                    self._connected = True
                    return True
                # no standard mapping -> raw joystick fallback
                self._js = pygame.joystick.Joystick(self._index)
                self._js.init()
                self._connected = True
                return True
        except Exception:
            pass
        self._connected = False
        self._next_probe = time.monotonic() + _RETRY_SECONDS
        return False

    def _read(self) -> set[str]:
        if not self._ok:
            return set()
        import pygame
        try:
            pygame.event.pump()
        except Exception:
            return set()
        if self._ctrl is None and self._js is None:
            if not self._connected and time.monotonic() < self._next_probe:
                return set()
            if not self._open():
                return set()
        try:
            # SDL does not raise on an unplugged pad, it just reads as idle for ever --
            # so ask, or plugging it back in would never be noticed.
            if not (self._ctrl.attached() if self._ctrl is not None
                    else pygame.joystick.get_count() > self._index):
                raise OSError("controller unplugged")
            return (self._read_controller() if self._ctrl is not None
                    else self._read_joystick())
        except Exception:                       # unplugged mid-poll
            self._ctrl = self._js = None
            self._connected = False
            self._next_probe = time.monotonic() + _RETRY_SECONDS
            return set()

    def _read_controller(self) -> set[str]:
        import pygame as pg
        c = self._ctrl
        out = {tok for tok, name in _SDL_BUTTONS
               if c.get_button(getattr(pg, "CONTROLLER_BUTTON_" + name))}
        out |= _stick("ls", c.get_axis(pg.CONTROLLER_AXIS_LEFTX),
                      c.get_axis(pg.CONTROLLER_AXIS_LEFTY))
        out |= _stick("rs", c.get_axis(pg.CONTROLLER_AXIS_RIGHTX),
                      c.get_axis(pg.CONTROLLER_AXIS_RIGHTY))
        if c.get_axis(pg.CONTROLLER_AXIS_TRIGGERLEFT) >= 32767 * _TRIGGER_THRESHOLD:
            out.add("lt")
        if c.get_axis(pg.CONTROLLER_AXIS_TRIGGERRIGHT) >= 32767 * _TRIGGER_THRESHOLD:
            out.add("rt")
        return out

    def _read_joystick(self) -> set[str]:
        """A pad with no standard mapping: every button, hat and axis by number."""
        j = self._js
        out = {f"btn{i}" for i in range(j.get_numbuttons()) if j.get_button(i)}
        for h in range(j.get_numhats()):
            hx, hy = j.get_hat(h)
            if hx:
                out.add(f"hat{h}_{'right' if hx > 0 else 'left'}")
            if hy:
                out.add(f"hat{h}_{'up' if hy > 0 else 'down'}")
        for a in range(j.get_numaxes()):
            v = j.get_axis(a) * 32767
            if v <= -_STICK_THRESHOLD:
                out.add(f"axis{a}-")
            elif v >= _STICK_THRESHOLD:
                out.add(f"axis{a}+")
        return out


def make_pad(index: int = 0):
    """The controller for player `index` (0 = P1, 1 = P2). Prefers SDL2 (all OSes,
    most brands); falls back to XInput on Windows, and to an inert pad otherwise."""
    p = SdlPad(index)
    if p.available:
        return p
    return XInputPad(index)


# ----------------------------------------------------------------- turbo
def apply_turbo(held: int, turbo_mask: int, frame: int, hz: int) -> int:
    """Chop the turbo-flagged buttons of `held` into an on/off train at `hz`.

    `frame` is a free-running count of EMULATED frames (not host frames), so the
    autofire rate is the same whether the emulator is fast-forwarding or crawling
    -- it is the console's own 60 Hz that the game counts, not the wall clock.

    Buttons without a turbo flag pass through untouched.
    """
    plain = held & ~turbo_mask
    fire = held & turbo_mask
    if not fire:
        return plain
    # A full press+release cycle at `hz`, held for the first half of it. Clamped
    # so 30 Hz (period 2) still alternates instead of collapsing to always-on.
    period = max(2, round(60 / max(1, hz)))
    if (frame % period) < (period // 2):
        return plain | fire
    return plain
