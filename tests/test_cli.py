from __future__ import annotations

import json

import pytest
from helpers import FakeFeatureDevice

from mx4 import cli
from mx4.config import DEFAULT_CONFIG_TOML
from mx4.errors import DeviceNotFound
from mx4.mouse import MX4

CAPS = bytes.fromhex("00 01 00 3c 08 00 7f ff")
INFO = bytes.fromhex("00 01 13 e1 1a 70 0f e7")


def long_payload(hex_bytes: str) -> bytes:
    raw = bytes.fromhex(hex_bytes)
    assert len(raw) <= 16
    return raw.ljust(16, b"\x00")


@pytest.fixture
def fake_open(monkeypatch):
    def install(device: FakeFeatureDevice):
        monkeypatch.setattr(cli, "_open", lambda args: MX4(device))
        return device

    return install


def queue_identity(device: FakeFeatureDevice) -> None:
    device.queue(0x0005, 0, bytes([11]))
    device.queue(0x0005, 1, b"MX Master 4".ljust(16, b"\x00"), long=True)
    device.queue(
        0x0003,
        0,
        bytes.fromhex("00 11 22 33 44 00 06 b0 42 c5 48 00 00 01 01").ljust(
            16, b"\x00"
        ),
        long=True,
    )
    device.queue(0x1004, 1, bytes([88, 4, 1]))


def queue_controls_rows(device: FakeFeatureDevice) -> None:
    device.queue(0x1B04, 0, b"\x02")
    device.queue(0x1B04, 1, long_payload("00 c3 01 00 31 00 02 00 01"), long=True)
    device.queue(0x1B04, 1, long_payload("01 a0 01 09 31 05 03 01 01"), long=True)


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])
    assert info.value.code == 0
    assert "mx4 0.1.0" in capsys.readouterr().out


def test_actions_command_lists_builtins_and_custom_syntax(capsys):
    assert cli.main(["actions"]) == 0
    out = capsys.readouterr().out
    assert "workspace_next" in out
    assert "KEY_LEFTMETA + KEY_PAGEDOWN" in out
    assert "cmd:notify-send hello" in out
    assert cli.main(["actions", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert any(row["name"] == "overview" and row["codes"] == [125] for row in rows)


def test_config_default_and_init_and_show(tmp_path, capsys):
    assert cli.main(["config", "default"]) == 0
    assert capsys.readouterr().out == DEFAULT_CONFIG_TOML
    assert cli.main(["config", "path"]) == 0
    assert capsys.readouterr().out.strip().endswith("mx4/config.toml")

    path = tmp_path / "mx4" / "config.toml"
    assert cli.main(["config", "init", "--path", str(path)]) == 0
    assert "wrote" in capsys.readouterr().out
    assert path.read_text() == DEFAULT_CONFIG_TOML
    assert cli.main(["config", "init", "--path", str(path)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert cli.main(["config", "init", "--path", str(path), "--force"]) == 0
    assert "wrote" in capsys.readouterr().out

    assert cli.main(["config", "show", "--config", str(path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["exists"] is True
    assert payload["config"]["haptics"]["level"] == 60
    assert len(payload["config"]["controls"]) == 2

    assert cli.main(["config", "show", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "gesture_button" in out and "workspace_next" in out

    assert cli.main(["config", "show", "--config", str(tmp_path / "missing.toml")]) == 1
    assert "not found" in capsys.readouterr().err


def test_haptic_play_parses_name_and_reports_result(fake_open, capsys):
    device = fake_open(FakeFeatureDevice())
    device.queue(0x19B0, 4, bytes([5, 0, 0]))
    assert cli.main(["haptic", "play", "happy-alert"]) == 0
    out = capsys.readouterr().out
    assert "played HAPPY_ALERT (0x05) x1" in out
    assert device.calls[-1] == (0x19B0, 4, b"\x05", None)


def test_haptic_play_unknown_waveform_does_not_need_device(monkeypatch, capsys):
    def forbidden(args):
        raise AssertionError("device must not be opened for a parse error")

    monkeypatch.setattr(cli, "_open", forbidden)
    assert cli.main(["haptic", "play", "bogus"]) == 2
    assert "unknown haptic waveform" in capsys.readouterr().err


def test_haptic_level_zero_disables_and_keeps_intensity(fake_open, capsys):
    device = fake_open(FakeFeatureDevice())
    device.queue(0x19B0, 1, bytes([0x01, 50, 0]))
    device.queue(0x19B0, 2, bytes([0x00, 50, 0]))
    assert cli.main(["haptic", "level", "0"]) == 0
    out = capsys.readouterr().out
    assert "disabled" in out and "level 50/100" in out
    assert device.calls[-1] == (0x19B0, 2, bytes([0x00, 50, 0]), None)


def test_haptic_level_out_of_range_returns_2(capsys):
    assert cli.main(["haptic", "level", "101"]) == 2
    assert "0..100" in capsys.readouterr().err


def test_force_set_json(fake_open, capsys):
    device = fake_open(FakeFeatureDevice())
    device.queue(0x19C0, 1, INFO, long=True)
    device.queue(0x19C0, 2, (5089).to_bytes(2, "big"))
    device.queue(0x19C0, 3, bytes([0, 0, 0]))
    device.queue(0x19C0, 2, (5200).to_bytes(2, "big"))
    assert cli.main(["force", "set", "5200", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"button": 0, "requested": 5200, "current": 5200}
    assert device.calls[-2] == (0x19C0, 3, b"\x00\x14\x50", None)


def test_status_text_and_json(fake_open, capsys):
    device = fake_open(FakeFeatureDevice())
    queue_identity(device)
    device.queue(0x19B0, 1, bytes([0x01, 60, 0]))
    device.queue(0x19B0, 0, CAPS, long=True)
    device.queue(0x19C0, 0, b"\x01")
    device.queue(0x19C0, 1, INFO, long=True)
    device.queue(0x19C0, 2, (5089).to_bytes(2, "big"))
    queue_controls_rows(device)
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "MX Master 4" in out
    assert "transport : /dev/hidraw4 (device index 0x01, software id 10)" in out
    assert "model     : 0xb042" in out
    assert "battery   : 88% (good, charging)" in out
    assert "haptics   : on, level 60/100, power save off, 16 waveforms" in out
    assert "force     : threshold 5089 (range 4071..6768, default 5089)" in out
    assert "controls  : 2 exposed (0x00c3 gesture_button, 0x01a0 sense_panel)" in out


def test_status_json_has_structured_fields(fake_open, capsys):
    device = fake_open(FakeFeatureDevice())
    queue_identity(device)
    device.queue(0x19B0, 1, bytes([0x83, 30, 0]))
    device.queue(0x19B0, 0, CAPS, long=True)
    device.queue(0x19C0, 0, b"\x01")
    device.queue(0x19C0, 1, INFO, long=True)
    device.queue(0x19C0, 2, (5090).to_bytes(2, "big"))
    queue_controls_rows(device)
    assert cli.main(["status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["model_id"] == 0xB042
    assert payload["battery"]["percent"] == 88
    assert payload["haptics"] == {
        "enabled": True,
        "intensity": 30,
        "power_save": True,
        "supported_waveforms": 16,
    }
    assert payload["force"]["current"] == 5090
    assert [item["name"] for item in payload["controls"]] == [
        "gesture_button",
        "sense_panel",
    ]


def test_features_command(fake_open, capsys):
    fake_open(FakeFeatureDevice())
    assert cli.main(["features"]) == 0
    out = capsys.readouterr().out
    assert "0x19b0" in out and "HapticFeedback" in out
    assert "0x1b04" in out and "ReprogControlsV4" in out
    assert "0x0000" in out and "Root" in out


def test_probe_json_contains_protocol_haptics_force_and_control_sections(
    fake_open, capsys
):
    device = fake_open(FakeFeatureDevice())
    device.queue(
        0x0003,
        0,
        bytes.fromhex("00 11 22 33 44 00 06 b0 42 c5 48 00 00 01 01").ljust(
            16, b"\x00"
        ),
        long=True,
    )
    device.queue(0x0005, 0, bytes([11]))
    device.queue(0x0005, 1, b"MX Master 4".ljust(16, b"\x00"), long=True)
    device.queue(0x1004, 1, bytes([88, 4, 1]))
    device.queue(0x19B0, 1, bytes([0x01, 60, 0]))
    device.queue(0x19B0, 0, CAPS, long=True)
    device.queue(0x19B0, 3, bytes([0, 0, 0]))
    device.queue(0x19C0, 0, b"\x01")
    device.queue(0x19C0, 1, INFO, long=True)
    device.queue(0x19C0, 2, (5089).to_bytes(2, "big"))
    device.queue(0x1B04, 0, b"\x01")
    device.queue(0x1B04, 1, long_payload("01 a0 01 09 31 05 03 01 01"), long=True)
    device.queue(0x1B04, 2, long_payload("01 a0 11 00 00 00"), long=True)
    assert cli.main(["probe", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["protocol_version"] == "4.5"
    assert payload["device_information"]["model_ids"] == [0xB042, 0xC548, 0]
    assert payload["haptics"]["capabilities"]["waveform_mask"] == "0x08007fff"
    assert payload["haptics"]["status"]["ready"] is True
    assert payload["force"]["buttons"][0]["info"]["current"] == 5089
    assert payload["controls"][0]["info"]["cid"] == 0x01A0
    assert payload["controls"][0]["reporting"]["raw_xy"] is True


def test_doctor_reports_failures_without_hardware(monkeypatch, capsys):
    monkeypatch.setattr(cli, "list_hidpp_nodes", list)

    def no_mouse(args):
        raise DeviceNotFound("no device")

    monkeypatch.setattr(cli, "_open", no_mouse)
    code = cli.main(["doctor"])
    assert code == 1
    out = capsys.readouterr().out
    assert "[!!] hidpp nodes" in out
    assert "[!!] mx master 4" in out
    assert "no device" in out


def test_daemon_subcommand_accepts_verbose_and_dry_run():
    args = cli.build_parser().parse_args(["daemon", "-v", "--dry-run"])
    assert args.verbose is True
    assert args.dry_run is True
    args = cli.build_parser().parse_args(["daemon"])
    assert args.verbose is False
