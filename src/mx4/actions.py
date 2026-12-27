"""Desktop actions: parse config bindings and inject them on Linux.

Key combos are emitted through a real ``/dev/uinput`` virtual keyboard. That
works on GNOME Wayland as well as X11 because the compositor sees ordinary
kernel input events; no X11-only tools or accessibility APIs are involved.
"""

from __future__ import annotations

import fcntl
import logging
import os
import struct
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Self

from .errors import ActionError, UInputError

logger = logging.getLogger(__name__)

# Linux input-event-codes.h values used by the built-in actions and config keys.
_KEY_CODES: dict[str, int] = {
    "KEY_ESC": 1,
    "KEY_1": 2,
    "KEY_2": 3,
    "KEY_3": 4,
    "KEY_4": 5,
    "KEY_5": 6,
    "KEY_6": 7,
    "KEY_7": 8,
    "KEY_8": 9,
    "KEY_9": 10,
    "KEY_0": 11,
    "KEY_MINUS": 12,
    "KEY_EQUAL": 13,
    "KEY_BACKSPACE": 14,
    "KEY_TAB": 15,
    "KEY_Q": 16,
    "KEY_W": 17,
    "KEY_E": 18,
    "KEY_R": 19,
    "KEY_T": 20,
    "KEY_Y": 21,
    "KEY_U": 22,
    "KEY_I": 23,
    "KEY_O": 24,
    "KEY_P": 25,
    "KEY_LEFTBRACE": 26,
    "KEY_RIGHTBRACE": 27,
    "KEY_ENTER": 28,
    "KEY_LEFTCTRL": 29,
    "KEY_A": 30,
    "KEY_S": 31,
    "KEY_D": 32,
    "KEY_F": 33,
    "KEY_G": 34,
    "KEY_H": 35,
    "KEY_J": 36,
    "KEY_K": 37,
    "KEY_L": 38,
    "KEY_SEMICOLON": 39,
    "KEY_APOSTROPHE": 40,
    "KEY_GRAVE": 41,
    "KEY_LEFTSHIFT": 42,
    "KEY_BACKSLASH": 43,
    "KEY_Z": 44,
    "KEY_X": 45,
    "KEY_C": 46,
    "KEY_V": 47,
    "KEY_B": 48,
    "KEY_N": 49,
    "KEY_M": 50,
    "KEY_COMMA": 51,
    "KEY_DOT": 52,
    "KEY_SLASH": 53,
    "KEY_RIGHTSHIFT": 54,
    "KEY_KPASTERISK": 55,
    "KEY_LEFTALT": 56,
    "KEY_SPACE": 57,
    "KEY_CAPSLOCK": 58,
    "KEY_F1": 59,
    "KEY_F2": 60,
    "KEY_F3": 61,
    "KEY_F4": 62,
    "KEY_F5": 63,
    "KEY_F6": 64,
    "KEY_F7": 65,
    "KEY_F8": 66,
    "KEY_F9": 67,
    "KEY_F10": 68,
    "KEY_NUMLOCK": 69,
    "KEY_SCROLLLOCK": 70,
    "KEY_KP7": 71,
    "KEY_KP8": 72,
    "KEY_KP9": 73,
    "KEY_KPMINUS": 74,
    "KEY_KP4": 75,
    "KEY_KP5": 76,
    "KEY_KP6": 77,
    "KEY_KPPLUS": 78,
    "KEY_KP1": 79,
    "KEY_KP2": 80,
    "KEY_KP3": 81,
    "KEY_KP0": 82,
    "KEY_KPDOT": 83,
    "KEY_F11": 87,
    "KEY_F12": 88,
    "KEY_KPENTER": 96,
    "KEY_KPSLASH": 98,
    "KEY_SYSRQ": 99,
    "KEY_RIGHTALT": 100,
    "KEY_HOME": 102,
    "KEY_UP": 103,
    "KEY_PAGEUP": 104,
    "KEY_LEFT": 105,
    "KEY_RIGHT": 106,
    "KEY_END": 107,
    "KEY_DOWN": 108,
    "KEY_PAGEDOWN": 109,
    "KEY_INSERT": 110,
    "KEY_DELETE": 111,
    "KEY_MUTE": 113,
    "KEY_VOLUMEDOWN": 114,
    "KEY_VOLUMEUP": 115,
    "KEY_PAUSE": 119,
    "KEY_LEFTMETA": 125,
    "KEY_RIGHTMETA": 126,
    "KEY_MENU": 139,
    "KEY_CALC": 140,
    "KEY_SLEEP": 142,
    "KEY_MAIL": 155,
    "KEY_BOOKMARKS": 156,
    "KEY_BACK": 158,
    "KEY_FORWARD": 159,
    "KEY_NEXTSONG": 163,
    "KEY_PLAYPAUSE": 164,
    "KEY_PREVIOUSSONG": 165,
    "KEY_STOPCD": 166,
    "KEY_HOMEPAGE": 172,
    "KEY_REFRESH": 173,
    "KEY_F13": 183,
    "KEY_F14": 184,
    "KEY_F15": 185,
    "KEY_F16": 186,
    "KEY_F17": 187,
    "KEY_F18": 188,
    "KEY_F19": 189,
    "KEY_F20": 190,
    "KEY_F21": 191,
    "KEY_F22": 192,
    "KEY_F23": 193,
    "KEY_F24": 194,
    "KEY_SEARCH": 217,
    "KEY_BRIGHTNESSDOWN": 224,
    "KEY_BRIGHTNESSUP": 225,
    "KEY_KBDILLUMTOGGLE": 228,
    "KEY_KBDILLUMDOWN": 229,
    "KEY_KBDILLUMUP": 230,
    "KEY_MICMUTE": 248,
}

KEY_CODES: dict[int, str] = {code: name for name, code in _KEY_CODES.items()}

_KEY_ALIASES: dict[str, str] = {
    "SUPER": "KEY_LEFTMETA",
    "META": "KEY_LEFTMETA",
    "WIN": "KEY_LEFTMETA",
    "WINDOWS": "KEY_LEFTMETA",
    "CMD": "KEY_LEFTMETA",
    "CONTROL": "KEY_LEFTCTRL",
    "CTRL": "KEY_LEFTCTRL",
    "ALT": "KEY_LEFTALT",
    "SHIFT": "KEY_LEFTSHIFT",
    "RETURN": "KEY_ENTER",
    "ESCAPE": "KEY_ESC",
    "PRINTSCREEN": "KEY_SYSRQ",
    "PRTSC": "KEY_SYSRQ",
    "PLAY": "KEY_PLAYPAUSE",
    "PLAY_PAUSE": "KEY_PLAYPAUSE",
    "NEXT": "KEY_NEXTSONG",
    "PREV": "KEY_PREVIOUSSONG",
    "VOLUP": "KEY_VOLUMEUP",
    "VOLDOWN": "KEY_VOLUMEDOWN",
    "MICMUTE": "KEY_MICMUTE",
    "MIC_MUTE": "KEY_MICMUTE",
}


def key_code(name: str | int) -> int:
    """Resolve ``KEY_PAGEUP``, ``PAGEUP``, ``SUPER``, or ``0x6d`` to a key code."""
    if isinstance(name, int):
        if 0 <= name <= 255:
            return name
        raise ActionError(f"key code {name} is outside 0..255")
    token = str(name).strip().upper().replace("-", "_").replace(" ", "_")
    if not token:
        raise ActionError("empty key name")
    if token in _KEY_ALIASES:
        token = _KEY_ALIASES[token]
    if not token.startswith("KEY_"):
        token = f"KEY_{token}"
    if token in _KEY_CODES:
        return _KEY_CODES[token]
    try:
        value = int(str(name).strip(), 0)
    except ValueError:
        value = None
    if value is not None and 0 <= value <= 255:
        return value
    raise ActionError(
        f"unknown key {name!r}; use a KEY_* name from linux/input-event-codes.h"
    )


BUILTINS: dict[str, tuple[str, ...]] = {
    "overview": ("KEY_LEFTMETA",),
    "app_grid": ("KEY_LEFTMETA", "KEY_A"),
    "workspace_prev": ("KEY_LEFTMETA", "KEY_PAGEUP"),
    "workspace_next": ("KEY_LEFTMETA", "KEY_PAGEDOWN"),
    "show_desktop": ("KEY_LEFTMETA", "KEY_D"),
    "minimize": ("KEY_LEFTMETA", "KEY_H"),
    "lock": ("KEY_LEFTMETA", "KEY_L"),
    "close_window": ("KEY_LEFTALT", "KEY_F4"),
    "fullscreen": ("KEY_F11",),
    "screenshot": ("KEY_SYSRQ",),
    "terminal": ("KEY_LEFTCTRL", "KEY_LEFTALT", "KEY_T"),
    "play_pause": ("KEY_PLAYPAUSE",),
    "next_track": ("KEY_NEXTSONG",),
    "prev_track": ("KEY_PREVIOUSSONG",),
    "volume_up": ("KEY_VOLUMEUP",),
    "volume_down": ("KEY_VOLUMEDOWN",),
    "mute": ("KEY_MUTE",),
    "mic_mute": ("KEY_MICMUTE",),
    "brightness_up": ("KEY_BRIGHTNESSUP",),
    "brightness_down": ("KEY_BRIGHTNESSDOWN",),
    "copy": ("KEY_LEFTCTRL", "KEY_C"),
    "paste": ("KEY_LEFTCTRL", "KEY_V"),
    "undo": ("KEY_LEFTCTRL", "KEY_Z"),
    "redo": ("KEY_LEFTCTRL", "KEY_LEFTSHIFT", "KEY_Z"),
}


@dataclass(frozen=True)
class Action:
    kind: str
    keys: tuple[int, ...] = ()
    command: str = ""
    source: str = ""

    @property
    def is_empty(self) -> bool:
        return self.kind == "none"

    def describe(self) -> str:
        if self.kind == "none":
            return "none"
        if self.kind == "keys":
            return "keys:" + " ".join(
                KEY_CODES.get(code, str(code)) for code in self.keys
            )
        return f"cmd:{self.command}"


def parse_action(value: str | None) -> Action:
    """Parse a binding value.

    * ``""`` or ``"none"`` -> no action
    * ``"workspace_next"`` -> a built-in action from :data:`BUILTINS`
    * ``"keys:KEY_LEFTMETA KEY_PAGEUP"`` or ``"keys:KEY_LEFTMETA+KEY_PAGEUP"``
    * ``"cmd:notify-send hello"`` -> run a shell command
    """
    source = "" if value is None else str(value).strip()
    if not source or source.lower() in {"none", "off"}:
        return Action(kind="none", source=source)
    lowered = source.lower()
    if lowered.startswith("cmd:"):
        command = source[4:].strip()
        if not command:
            raise ActionError("cmd: action has an empty command")
        return Action(kind="command", command=command, source=source)
    if lowered.startswith("keys:"):
        body = source[5:].strip().replace("+", " ")
        tokens = body.split()
        if not tokens:
            raise ActionError("keys: action has no key names")
        return Action(
            kind="keys", keys=tuple(key_code(token) for token in tokens), source=source
        )
    builtin_name = lowered.removeprefix("builtin:").replace("-", "_").replace(" ", "_")
    if builtin_name in BUILTINS:
        keys = tuple(key_code(name) for name in BUILTINS[builtin_name])
        return Action(kind="keys", keys=keys, source=source)
    known = ", ".join(sorted(BUILTINS))
    raise ActionError(
        f"unknown action {source!r}; use a built-in ({known}), 'keys:...', 'cmd:...', or 'none'"
    )


# -- uinput virtual keyboard --------------------------------------------------

EV_SYN = 0x00
EV_KEY = 0x01
SYN_REPORT = 0x00
BUS_USB = 0x03

_IOC_WRITE = 1
_IOC_NRBITS = 8
_IOC_TYPEBITS = 8
_IOC_SIZEBITS = 14
_IOC_NRSHIFT = 0
_IOC_TYPESHIFT = _IOC_NRSHIFT + _IOC_NRBITS
_IOC_SIZESHIFT = _IOC_TYPESHIFT + _IOC_TYPEBITS
_IOC_DIRSHIFT = _IOC_SIZESHIFT + _IOC_SIZEBITS


def _iow(type_char: str, number: int, size: int) -> int:
    return (
        (_IOC_WRITE << _IOC_DIRSHIFT)
        | (size << _IOC_SIZESHIFT)
        | (ord(type_char) << _IOC_TYPESHIFT)
        | (number << _IOC_NRSHIFT)
    )


UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_DEV_SETUP = _iow("U", 3, 92)
UI_SET_EVBIT = _iow("U", 100, 4)
UI_SET_KEYBIT = _iow("U", 101, 4)

UINPUT_PATH = "/dev/uinput"


class VirtualKeyboard:
    """A minimal uinput keyboard supporting key combos on X11 and Wayland."""

    def __init__(
        self, *, path: str = UINPUT_PATH, name: str = "MX4 SDK virtual keyboard"
    ) -> None:
        self.path = path
        self.name = name
        self._fd: int | None = None
        self._open()

    def _open(self) -> None:
        flags = os.O_WRONLY | os.O_NONBLOCK
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        try:
            fd = os.open(self.path, flags)
        except PermissionError as exc:
            raise UInputError(
                f"cannot open {self.path}: permission denied. Install packaging/udev/99-mx4.rules "
                "(or grant your user access to /dev/uinput), then re-login."
            ) from exc
        except FileNotFoundError as exc:
            raise UInputError(
                f"{self.path} does not exist; is the uinput kernel module loaded?"
            ) from exc
        except OSError as exc:
            raise UInputError(f"cannot open {self.path}: {exc}") from exc
        try:
            fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
            for code in range(256):
                fcntl.ioctl(fd, UI_SET_KEYBIT, code)
            setup = struct.pack(
                "80sHHHHI",
                self.name.encode("utf-8")[:79],
                BUS_USB,
                0x1209,
                0x4D58,
                1,
                0,
            )
            fcntl.ioctl(fd, UI_DEV_SETUP, setup)
            fcntl.ioctl(fd, UI_DEV_CREATE)
        except OSError as exc:
            os.close(fd)
            raise UInputError(f"failed to create uinput keyboard: {exc}") from exc
        self._fd = fd
        time.sleep(0.15)  # let udev/seat finish recognizing the new device

    def write_event(self, event_type: int, code: int, value: int) -> None:
        if self._fd is None:
            raise UInputError("virtual keyboard is closed")
        now = time.time()
        sec = int(now)
        usec = int((now - sec) * 1_000_000)
        try:
            os.write(
                self._fd, struct.pack("@llHHi", sec, usec, event_type, code, value)
            )
        except OSError as exc:
            raise UInputError(f"uinput write failed: {exc}") from exc

    def sync(self) -> None:
        self.write_event(EV_SYN, SYN_REPORT, 0)

    def press(self, code: int) -> None:
        self.write_event(EV_KEY, int(code), 1)

    def release(self, code: int) -> None:
        self.write_event(EV_KEY, int(code), 0)

    def combo(self, *codes: int, hold_ms: float = 25.0) -> None:
        if not codes:
            return
        for code in codes:
            self.press(code)
        self.sync()
        time.sleep(max(0.0, hold_ms) / 1000.0)
        for code in reversed(codes):
            self.release(code)
        self.sync()

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            fcntl.ioctl(fd, UI_DEV_DESTROY)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001, S110 - best-effort finalizer
            pass


class ActionRunner:
    """Execute parsed actions, creating the virtual keyboard only on demand."""

    def __init__(
        self,
        *,
        dry_run: bool = False,
        keyboard_factory: Callable[[], VirtualKeyboard] | None = None,
        spawn: Callable[[str], object] | None = None,
    ) -> None:
        self.dry_run = dry_run
        self._keyboard_factory = keyboard_factory or VirtualKeyboard
        self._spawn = spawn or self._default_spawn
        self._keyboard: VirtualKeyboard | None = None

    @staticmethod
    def _default_spawn(command: str) -> object:
        return subprocess.Popen(
            command,
            shell=True,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def run(self, action: Action) -> bool:
        """Run one action; returns False only for an empty action."""
        if action.is_empty:
            return False
        if self.dry_run:
            logger.info("[dry-run] %s", action.describe())
            return True
        if action.kind == "command":
            try:
                self._spawn(action.command)
            except OSError as exc:
                raise ActionError(
                    f"could not start command {action.command!r}: {exc}"
                ) from exc
            return True
        if action.kind == "keys":
            if self._keyboard is None:
                self._keyboard = self._keyboard_factory()
            self._keyboard.combo(*action.keys)
            return True
        raise ActionError(f"unknown action kind {action.kind!r}")

    def close(self) -> None:
        keyboard, self._keyboard = self._keyboard, None
        if keyboard is not None:
            keyboard.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
