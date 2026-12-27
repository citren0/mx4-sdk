from __future__ import annotations

import struct
from dataclasses import FrozenInstanceError

import pytest

from mx4.actions import (
    BUILTINS,
    EV_KEY,
    KEY_CODES,
    UI_DEV_CREATE,
    UI_DEV_DESTROY,
    UI_DEV_SETUP,
    UI_SET_EVBIT,
    UI_SET_KEYBIT,
    ActionRunner,
    VirtualKeyboard,
    key_code,
    parse_action,
)
from mx4.errors import ActionError, UInputError


def test_uinput_ioctl_numbers_match_linux_headers():
    assert UI_DEV_SETUP == 0x405C5503
    assert UI_DEV_CREATE == 0x5501
    assert UI_DEV_DESTROY == 0x5502
    assert UI_SET_EVBIT == 0x40045564
    assert UI_SET_KEYBIT == 0x40045565
    assert struct.calcsize("80sHHHHI") == 92
    assert struct.calcsize("@llHHi") == 24
    assert EV_KEY == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("workspace_next", ("KEY_LEFTMETA", "KEY_PAGEDOWN")),
        ("workspace-next", ("KEY_LEFTMETA", "KEY_PAGEDOWN")),
        ("builtin:overview", ("KEY_LEFTMETA",)),
        ("show desktop", ("KEY_LEFTMETA", "KEY_D")),
    ],
)
def test_parse_builtin_actions(text, expected):
    action = parse_action(text)
    assert action.kind == "keys"
    assert action.keys == tuple(key_code(key) for key in expected)
    assert action.describe().startswith("keys:")
    assert not action.is_empty


@pytest.mark.parametrize("text", ["", "   ", None, "none", "NONE", "off"])
def test_empty_actions(text):
    action = parse_action(text)
    assert action.is_empty
    assert action.kind == "none"
    assert action.describe() == "none"


def test_parse_keys_action_accepts_spaces_and_plus():
    a = parse_action("keys:KEY_LEFTMETA KEY_PAGEUP")
    b = parse_action("keys:SUPER+PAGEUP")
    assert a.kind == b.kind == "keys"
    assert a.keys == b.keys == (key_code("KEY_LEFTMETA"), key_code("KEY_PAGEUP"))
    c = parse_action("keys:0x7d 109")
    assert c.keys == (125, 109)


def test_parse_command_action_preserves_shell_text():
    action = parse_action("cmd:notify-send 'hello world' && echo done")
    assert action.kind == "command"
    assert action.command == "notify-send 'hello world' && echo done"
    assert action.describe() == "cmd:notify-send 'hello world' && echo done"


@pytest.mark.parametrize(
    "text", ["cmd:", "keys:", "keys:   ", "not_a_real_action", "builtin:"]
)
def test_invalid_actions_raise_action_error(text):
    with pytest.raises(ActionError):
        parse_action(text)


def test_key_code_aliases_and_names():
    assert key_code("SUPER") == 125
    assert key_code("meta") == 125
    assert key_code("WIN") == 125
    assert key_code("PAGEUP") == 104
    assert key_code("KEY_PAGEDOWN") == 109
    assert key_code("KEY_ENTER") == 28
    assert key_code("return") == 28
    assert key_code("PRINTSCREEN") == 99
    assert key_code("VOLUP") == 115
    assert key_code("mic-mute") == 248
    assert key_code(0x6D) == 109
    assert key_code("0x6d") == 109
    assert key_code("109") == 109
    assert key_code("ctrl") == 29


@pytest.mark.parametrize("name", ["KEY_DOES_NOT_EXIST", "banana", "", 256, -1, "0x100"])
def test_unknown_keys_raise_action_error(name):
    with pytest.raises(ActionError):
        key_code(name)


def test_every_builtin_action_uses_known_keys():
    assert BUILTINS
    for name, keys in BUILTINS.items():
        parsed = parse_action(name)
        assert parsed.kind == "keys", name
        assert parsed.keys == tuple(key_code(key) for key in keys)
        assert all(code in KEY_CODES for code in parsed.keys)


def test_action_dataclass_is_frozen():
    action = parse_action("cmd:true")
    with pytest.raises(FrozenInstanceError):
        action.kind = "keys"  # type: ignore[misc]


class FakeKeyboard:
    def __init__(self):
        self.combos = []
        self.closed = False

    def combo(self, *codes, hold_ms=25.0):
        self.combos.append(tuple(codes))

    def close(self):
        self.closed = True


def test_action_runner_executes_command_through_spawn():
    spawned = []
    runner = ActionRunner(spawn=spawned.append)
    assert runner.run(parse_action("cmd:notify-send hi")) is True
    assert spawned == ["notify-send hi"]


def test_action_runner_creates_keyboard_lazily_and_runs_combos():
    keyboards = []

    def factory():
        keyboard = FakeKeyboard()
        keyboards.append(keyboard)
        return keyboard

    runner = ActionRunner(keyboard_factory=factory)
    assert runner.run(parse_action("")) is False
    assert keyboards == []
    assert runner.run(parse_action("workspace_next")) is True
    assert runner.run(parse_action("overview")) is True
    assert len(keyboards) == 1
    assert keyboards[0].combos == [(125, 109), (125,)]
    runner.close()
    assert keyboards[0].closed is True


def test_action_runner_dry_run_never_creates_or_spawns():
    def forbidden(*args, **kwargs):
        raise AssertionError("must not run in dry-run mode")

    runner = ActionRunner(dry_run=True, spawn=forbidden, keyboard_factory=forbidden)
    assert runner.run(parse_action("cmd:true")) is True
    assert runner.run(parse_action("workspace_next")) is True


def test_action_runner_wraps_spawn_failure():
    def failing_spawn(command):
        raise OSError("boom")

    runner = ActionRunner(spawn=failing_spawn)
    with pytest.raises(ActionError):
        runner.run(parse_action("cmd:true"))


def test_action_runner_propagates_uinput_error():
    def failing_factory():
        raise UInputError("no /dev/uinput")

    runner = ActionRunner(keyboard_factory=failing_factory)
    with pytest.raises(UInputError):
        runner.run(parse_action("overview"))


def test_virtual_keyboard_emits_uinput_setup_events_and_destroy(monkeypatch):
    import mx4.actions as actions_module

    calls = []
    writes = []

    def fake_open(path, flags):
        calls.append(("open", path, flags))
        return 42

    def fake_ioctl(fd, request, arg=0):
        calls.append(("ioctl", fd, request, arg))
        return 0

    def fake_write(fd, data):
        writes.append((fd, data))
        return len(data)

    def fake_close(fd):
        calls.append(("close", fd))

    monkeypatch.setattr(actions_module.os, "open", fake_open)
    monkeypatch.setattr(actions_module.fcntl, "ioctl", fake_ioctl)
    monkeypatch.setattr(actions_module.os, "write", fake_write)
    monkeypatch.setattr(actions_module.os, "close", fake_close)
    monkeypatch.setattr(actions_module.time, "sleep", lambda _seconds: None)

    keyboard = VirtualKeyboard()
    keyboard.combo(125, 109)
    keyboard.close()

    assert calls[0][0] == "open" and calls[0][1] == "/dev/uinput"
    ioctl_requests = [call[2] for call in calls if call[0] == "ioctl"]
    assert ioctl_requests[0] == UI_SET_EVBIT
    assert ioctl_requests.count(UI_SET_KEYBIT) == 256
    assert UI_DEV_SETUP in ioctl_requests
    setup_arg = next(
        call[3] for call in calls if call[0] == "ioctl" and call[2] == UI_DEV_SETUP
    )
    assert len(setup_arg) == 92
    assert setup_arg.startswith(b"MX4 SDK virtual keyboard")
    assert UI_DEV_CREATE in ioctl_requests
    assert UI_DEV_DESTROY in ioctl_requests
    events = [struct.unpack("@llHHi", data) for _fd, data in writes]
    assert [
        (event_type, code, value) for _s, _us, event_type, code, value in events
    ] == [
        (EV_KEY, 125, 1),
        (EV_KEY, 109, 1),
        (0, 0, 0),
        (EV_KEY, 109, 0),
        (EV_KEY, 125, 0),
        (0, 0, 0),
    ]
    assert calls[-1] == ("close", 42)


def test_virtual_keyboard_missing_node_raises_uinput_error(tmp_path):
    with pytest.raises(UInputError):
        VirtualKeyboard(path=str(tmp_path / "no-uinput"))
