from __future__ import annotations

from pathlib import Path

import pytest

from mx4.config import (
    DEFAULT_CONFIG_TOML,
    Config,
    ControlConfig,
    builtin_action_names,
    default_config_path,
    load_config,
    parse_config,
    write_default_config,
)
from mx4.errors import ConfigError


def test_default_config_parses_with_expected_controls_and_bindings():
    config = parse_config(DEFAULT_CONFIG_TOML)
    assert isinstance(config, Config)
    assert config.device.path == "auto" and config.device.index is None
    assert config.device.software_id == 10
    assert config.haptics.enabled and config.haptics.level == 60
    assert config.haptics.on_press == "subtle_collision"
    assert config.haptics.on_gesture == "damp_state_change"
    assert config.haptics.on_tick is None
    assert config.force.threshold == 0
    assert [control.name for control in config.controls] == [
        "gesture_button",
        "sense_panel",
    ]
    assert [control.cid for control in config.controls] == [0x00C3, 0x01A0]
    assert config.controls[0].bindings["tap"] == "app_grid"
    assert config.controls[0].bindings["swipe_left"] == "workspace_prev"
    assert config.controls[0].bindings["swipe_right"] == "workspace_next"
    assert config.controls[0].bindings["swipe_up"] == "show_desktop"
    assert config.controls[0].bindings["swipe_down"] == "minimize"
    assert config.controls[0].bindings["hold"] == "none"
    assert config.controls[1].bindings["tap"] == "overview"


def test_default_config_round_trips_as_text():
    assert DEFAULT_CONFIG_TOML.endswith("\n")
    assert "[[controls]]" in DEFAULT_CONFIG_TOML
    assert parse_config(DEFAULT_CONFIG_TOML) == parse_config(DEFAULT_CONFIG_TOML)


def test_partial_config_keeps_default_controls_and_device():
    config = parse_config("[haptics]\nlevel = 85\nenabled = false\n")
    assert config.haptics.level == 85 and not config.haptics.enabled
    assert config.device.path == "auto" and config.device.software_id == 10
    assert len(config.controls) == 2
    assert config.force.threshold == 0


def test_empty_config_uses_all_defaults():
    config = parse_config("")
    assert config == parse_config(DEFAULT_CONFIG_TOML)


def test_custom_control_values_and_actions_parse():
    text = """
[device]
path = "/dev/hidraw4"
index = 3
software_id = 0x0B

[haptics]
enabled = true
level = 15
power_save = true
on_press = ""
on_gesture = "0x05"
on_tick = "tick"
min_interval_ms = 0

[force]
threshold = 5200

[[controls]]
name = "gesture"
cid = 0x00c3
raw_xy = false
threshold = 55
hold_ms = 0
bindings = { tap = "keys:SUPER+PAGEUP", swipe_left = 'cmd:echo "hi"', hold = "none" }
"""
    config = parse_config(text)
    assert config.device.path == "/dev/hidraw4"
    assert config.device.index == 3
    assert config.device.software_id == 11
    assert (
        config.haptics.enabled,
        config.haptics.level,
        config.haptics.power_save,
    ) == (True, 15, True)
    assert config.haptics.on_press is None
    assert config.haptics.on_gesture == "happy_alert"
    assert config.haptics.on_tick == "sharp_state_change"
    assert config.haptics.min_interval_ms == 0
    assert config.force.threshold == 5200
    assert config.controls == (
        ControlConfig(
            name="gesture",
            cid=0x00C3,
            enabled=True,
            raw_xy=False,
            threshold=55,
            hold_ms=0,
            bindings={
                "tap": "keys:SUPER+PAGEUP",
                "swipe_left": 'cmd:echo "hi"',
                "hold": "none",
            },
        ),
    )


def test_index_string_auto_and_hex_strings_are_accepted():
    config = parse_config('[device]\nindex = "auto"\nsoftware_id = "0x0a"\n')
    assert config.device.index is None and config.device.software_id == 10


@pytest.mark.parametrize(
    "text",
    [
        "[unknown]\nfoo = 1",
        "[device]\nfoo = 1",
        "[device]\npath = 3",
        "[device]\nindex = 256",
        "[device]\nsoftware_id = 0",
        "[device]\nsoftware_id = 16",
        "[haptics]\nlevel = 101",
        "[haptics]\nlevel = -1",
        "[haptics]\nenabled = 1",
        "[haptics]\npower_save = 'yes'",
        "[haptics]\non_gesture = 'not_a_waveform'",
        "[haptics]\nmin_interval_ms = -1",
        "[force]\nthreshold = 65536",
        "[force]\nthreshold = -1",
        "[[controls]]\nname = 'x'",
        "[[controls]]\ncid = 0",
        "[[controls]]\ncid = 0x00c3\nbindings = { nope = 'overview' }",
        "[[controls]]\ncid = 0x00c3\nbindings = { tap = 'not_an_action' }",
        "[[controls]]\ncid = 0x00c3\nbindings = { tap = 5 }",
        "[[controls]]\ncid = 0x00c3\nname = 'a'\n[[controls]]\ncid = 0x00c3\nname = 'b'",
        "[[controls]]\ncid = 0x00c3\nname = 'a'\n[[controls]]\ncid = 0x01a0\nname = 'a'",
        "[[controls]]\ncid = 0x00c3\nnot_a_key = 1",
        "[controls]",
        "level = 50",
        "[haptics\nlevel = 50",
    ],
)
def test_invalid_configs_raise_config_error(text):
    with pytest.raises(ConfigError):
        parse_config(text)


def test_boolean_values_are_not_accepted_as_integers():
    with pytest.raises(ConfigError):
        parse_config("[haptics]\nlevel = true")


def test_load_config_missing_default_uses_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_config_path() == tmp_path / "mx4" / "config.toml"
    assert load_config() == parse_config(DEFAULT_CONFIG_TOML)


def test_load_config_reads_xdg_file(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = tmp_path / "mx4" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text("[haptics]\nlevel = 33\n")
    config = load_config()
    assert config.haptics.level == 33


def test_load_config_missing_explicit_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.toml")


def test_write_default_config_refuses_overwrite_unless_forced(tmp_path):
    path = tmp_path / "nested" / "config.toml"
    written = write_default_config(path)
    assert written == path
    assert path.read_text() == DEFAULT_CONFIG_TOML
    with pytest.raises(ConfigError):
        write_default_config(path)
    path.write_text("[haptics]\nlevel = 1\n")
    write_default_config(path, force=True)
    assert path.read_text() == DEFAULT_CONFIG_TOML


def test_builtin_action_names_are_sorted_and_nonempty():
    names = builtin_action_names()
    assert names == tuple(sorted(names))
    assert {"workspace_next", "overview", "show_desktop", "minimize"} <= set(names)


def test_example_config_parses_and_uses_documented_features():
    text = (
        Path(__file__).resolve().parent.parent / "examples" / "config.toml"
    ).read_text()
    config = parse_config(text)
    assert config.haptics.level == 70
    assert config.haptics.on_tick == "subtle_collision"
    assert config.controls[0].bindings["hold"] == "terminal"
    assert config.controls[1].threshold == 80
    assert config.controls[1].bindings["swipe_up"] == "volume_up"
