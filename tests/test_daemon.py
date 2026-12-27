from __future__ import annotations

from collections import deque
from dataclasses import replace

from helpers import report

from mx4.config import DEFAULT_CONFIG_TOML, parse_config
from mx4.daemon import Daemon
from mx4.errors import DeviceNotFound, FeatureCallError, UInputError
from mx4.features.controls import (
    CidFlags,
    ControlInfo,
    ControlReporting,
    ControlsFeature,
    DivertedButtonsEvent,
    RawMouseMoveEvent,
    RawWheelEvent,
)
from mx4.features.haptics import HapticConfig


class FakeHaptics:
    def __init__(
        self, *, enabled: bool = False, intensity: int = 50, power_save: bool = False
    ):
        flags = (1 if enabled else 0) | (2 if power_save else 0)
        self.config = HapticConfig(
            flags=flags, intensity=intensity, level_count=0, level_step=0
        )
        self.set_calls: list[tuple[bool | None, bool | None, int | None]] = []
        self.played: list[str] = []

    def configuration(self):
        return self.config

    def set_configuration(self, *, enabled=None, power_save=None, intensity=None):
        self.set_calls.append((enabled, power_save, intensity))
        flags = self.config.flags
        if enabled is not None:
            flags = (flags | 1) if enabled else (flags & ~1)
        if power_save is not None:
            flags = (flags | 2) if power_save else (flags & ~2)
        self.config = HapticConfig(
            flags=flags,
            intensity=self.config.intensity if intensity is None else intensity,
            level_count=self.config.level_count,
            level_step=self.config.level_step,
        )
        return self.config

    def play(self, waveform):
        self.played.append(str(waveform).lower())


class _DecoderDevice:
    device_index = 1

    def feature_index(self, feature_id: int) -> int:
        return 7


class FakeControls:
    def __init__(self, infos: list[ControlInfo] | None = None):
        self.infos = (
            infos if infos is not None else [make_info(0x00C3), make_info(0x01A0)]
        )
        self.state = {
            info.cid: ControlReporting(cid=info.cid, diverted=False, raw_xy=False)
            for info in self.infos
        }
        self.divert_calls: list[tuple[int, bool, bool | None]] = []
        self.restore_calls: list[ControlReporting] = []
        self.list_error: Exception | None = None
        self.decoder = ControlsFeature(_DecoderDevice())

    def list_controls(self):
        if self.list_error is not None:
            raise self.list_error
        return list(self.infos)

    def get_reporting(self, cid: int):
        return self.state[cid]

    def divert(self, cid: int, *, enabled: bool = True, raw_xy: bool | None = None):
        self.divert_calls.append((cid, enabled, raw_xy))
        old = self.state[cid]
        if enabled:
            new_raw = old.raw_xy if raw_xy is None else raw_xy
        else:
            new_raw = False if raw_xy is None else raw_xy
        self.state[cid] = replace(old, diverted=enabled, raw_xy=new_raw)
        return self.state[cid]

    def restore(self, reporting: ControlReporting):
        self.restore_calls.append(reporting)
        self.state[reporting.cid] = reporting
        return reporting

    def decode_event(self, report_):
        return self.decoder.decode_event(report_)


def make_info(cid: int, *, flags: CidFlags | None = None) -> ControlInfo:
    if flags is None:
        flags = (
            CidFlags.MOUSE
            | CidFlags.REPROGRAMMABLE
            | CidFlags.DIVERTABLE
            | CidFlags.RAW_XY
        )
    return ControlInfo(
        cid=cid, task_id=0x0100 + cid, flags=flags, position=0, group=1, group_mask=1
    )


class FakeForce:
    def __init__(self, value: int = 5089):
        self.value = value
        self.set_calls: list[tuple[int, int]] = []

    def get_threshold(self, index: int = 0) -> int:
        return self.value

    def set_threshold(self, value: int, index: int = 0) -> int:
        self.set_calls.append((value, index))
        self.value = value
        return value


class FakeDevice:
    def __init__(self):
        self.device_index = 1
        self.software_id = 10
        self.incoming: deque = deque()

    def read_notifications(self, timeout: float = 0.0):
        out = list(self.incoming)
        self.incoming.clear()
        return out


class FakeMouse:
    def __init__(
        self,
        *,
        infos: list[ControlInfo] | None = None,
        haptics: FakeHaptics | None = None,
    ):
        self.path = "/dev/hidraw4"
        self.device_index = 1
        self.device = FakeDevice()
        self.haptics = haptics or FakeHaptics()
        self.controls = FakeControls(infos)
        self.force = FakeForce()
        self.closed = False

    def name(self) -> str:
        return "MX Master 4"

    def close(self) -> None:
        self.closed = True


class FakeRunner:
    def __init__(self, *, error: Exception | None = None):
        self.actions = []
        self.closed = False
        self.error = error

    def run(self, action):
        if self.error is not None:
            raise self.error
        self.actions.append(action)
        return True

    def close(self) -> None:
        self.closed = True


def make_daemon(
    config_text: str | None = None,
    *,
    mouse: FakeMouse | None = None,
    runner: FakeRunner | None = None,
    connect: bool = True,
):
    config = parse_config(
        config_text if config_text is not None else DEFAULT_CONFIG_TOML
    )
    mouse = mouse or FakeMouse()
    runner = runner or FakeRunner()
    daemon = Daemon(config, opener=lambda _device: mouse, runner=runner)
    if connect:
        assert daemon.connect() is True
    return daemon, mouse, runner


def test_connect_applies_haptics_and_diverts_both_controls():
    daemon, mouse, _ = make_daemon()
    assert mouse.haptics.set_calls == [(True, False, 60)]
    assert mouse.haptics.config.enabled and mouse.haptics.config.intensity == 60
    assert mouse.controls.divert_calls == [(0x00C3, True, True), (0x01A0, True, True)]
    assert set(daemon._active) == {0x00C3, 0x01A0}
    assert set(daemon._saved_reporting) == {0x00C3, 0x01A0}
    assert all(
        not r.diverted and not r.raw_xy for r in daemon._saved_reporting.values()
    )
    assert mouse.force.set_calls == []


def test_connect_skips_haptic_write_when_device_already_matches():
    mouse = FakeMouse(haptics=FakeHaptics(enabled=True, intensity=60, power_save=False))
    daemon, mouse, _ = make_daemon(mouse=mouse)
    assert mouse.haptics.set_calls == []
    assert set(daemon._active) == {0x00C3, 0x01A0}


def test_shutdown_restores_reporting_haptics_and_force():
    mouse = FakeMouse()
    runner = FakeRunner()
    daemon, mouse, runner = make_daemon(
        "[force]\nthreshold = 5200\n", mouse=mouse, runner=runner
    )
    assert mouse.force.set_calls == [(5200, 0)]
    assert mouse.force.value == 5200
    daemon.shutdown()
    assert mouse.closed is True
    assert mouse.force.set_calls[-1] == (5089, 0)
    assert mouse.force.value == 5089
    assert mouse.haptics.set_calls[-1] == (False, False, 50)
    assert [r.cid for r in mouse.controls.restore_calls] == [0x00C3, 0x01A0]
    assert all(not r.diverted and not r.raw_xy for r in mouse.controls.restore_calls)
    assert daemon.mouse is None and daemon._active == {}
    # The injected runner is owned by the caller and is not closed by the daemon.
    assert runner.closed is False
    daemon.shutdown()  # idempotent
    assert len(mouse.controls.restore_calls) == 2


def test_connect_skips_missing_and_non_divertable_controls():
    gesture = make_info(0x00C3, flags=CidFlags.MOUSE)  # not divertable
    mouse = FakeMouse(infos=[gesture])
    daemon, mouse, _ = make_daemon(mouse=mouse)
    assert daemon._active == {}
    assert mouse.controls.divert_calls == []
    assert mouse.haptics.set_calls == [(True, False, 60)]


def test_control_without_raw_xy_capability_diverts_without_raw_xy_and_cannot_swipe():
    gesture = make_info(0x00C3, flags=CidFlags.MOUSE | CidFlags.DIVERTABLE)
    mouse = FakeMouse(infos=[gesture, make_info(0x01A0)])
    daemon, mouse, runner = make_daemon(mouse=mouse)
    assert (0x00C3, True, False) in mouse.controls.divert_calls
    assert daemon._effective_raw_xy[0x00C3] is False
    daemon.handle_event(DivertedButtonsEvent((0x00C3,)), now=0)
    daemon.handle_event(RawMouseMoveEvent(200, 0), now=0.01)
    daemon.handle_event(DivertedButtonsEvent(()), now=0.02)
    assert len(runner.actions) == 1
    assert runner.actions[0].source == "app_grid"


def test_haptic_failure_during_connect_rolls_back_and_closes(monkeypatch):
    mouse = FakeMouse()

    def fail():
        raise FeatureCallError(0x04, 0x19B0, 1)

    monkeypatch.setattr(mouse.haptics, "configuration", fail)
    daemon, mouse, _ = make_daemon(mouse=mouse, connect=False)
    assert daemon.connect() is False
    assert daemon.mouse is None
    assert mouse.closed is True


def test_opener_failure_returns_false_without_raising():
    config = parse_config(DEFAULT_CONFIG_TOML)

    def fail(_device):
        raise DeviceNotFound("no mouse")

    daemon = Daemon(config, opener=fail, runner=FakeRunner())
    assert daemon.connect() is False
    assert daemon.mouse is None


def test_tap_plays_press_and_confirmation_and_runs_app_grid():
    daemon, mouse, runner = make_daemon()
    daemon.handle_event(DivertedButtonsEvent((0x00C3,)), now=100.0)
    assert mouse.haptics.played == ["subtle_collision"]
    daemon.handle_event(DivertedButtonsEvent(()), now=100.05)
    assert mouse.haptics.played == ["subtle_collision", "damp_state_change"]
    assert len(runner.actions) == 1
    action = runner.actions[0]
    assert (
        action.kind == "keys"
        and action.keys == (125, 30)
        and action.source == "app_grid"
    )


def test_swipe_right_runs_workspace_next():
    daemon, _, runner = make_daemon()
    daemon.handle_event(DivertedButtonsEvent((0x00C3,)), now=200.0)
    daemon.handle_event(RawMouseMoveEvent(60, 0), now=200.01)
    daemon.handle_event(RawMouseMoveEvent(60, 0), now=200.02)
    daemon.handle_event(RawMouseMoveEvent(20, 0), now=200.03)
    daemon.handle_event(DivertedButtonsEvent(()), now=200.04)
    assert len(runner.actions) == 1
    assert runner.actions[0].keys == (125, 109)
    assert runner.actions[0].source == "workspace_next"


def test_sense_panel_tap_runs_overview_and_controls_are_independent():
    daemon, _, runner = make_daemon()
    daemon.handle_event(DivertedButtonsEvent((0x00C3, 0x01A0)), now=0.0)
    daemon.handle_event(
        DivertedButtonsEvent((0x00C3,)), now=0.02
    )  # panel released first
    assert len(runner.actions) == 1 and runner.actions[0].source == "overview"
    daemon.handle_event(DivertedButtonsEvent(()), now=0.04)
    assert [action.source for action in runner.actions] == ["overview", "app_grid"]


def test_hold_binding_runs_on_long_press():
    text = DEFAULT_CONFIG_TOML.replace('hold = "none"', 'hold = "overview"', 1)
    daemon, mouse, runner = make_daemon(text)
    daemon.handle_event(DivertedButtonsEvent((0x00C3,)), now=0.0)
    daemon.handle_event(DivertedButtonsEvent(()), now=0.500)
    assert [action.source for action in runner.actions] == ["overview"]
    assert runner.actions[0].keys == (125,)
    assert mouse.haptics.played == ["subtle_collision", "damp_state_change"]


def test_unbound_hold_only_plays_the_press_pulse():
    daemon, mouse, runner = make_daemon()
    daemon.handle_event(DivertedButtonsEvent((0x00C3,)), now=0.0)
    daemon.handle_event(DivertedButtonsEvent(()), now=0.600)
    assert runner.actions == []
    assert mouse.haptics.played == ["subtle_collision"]


def test_on_tick_is_rate_limited_but_confirmation_bypasses_the_limit():
    text = DEFAULT_CONFIG_TOML.replace(
        'on_tick = ""', 'on_tick = "subtle_collision"', 1
    ).replace("min_interval_ms = 120", "min_interval_ms = 60000", 1)
    daemon, mouse, runner = make_daemon(text)
    daemon.handle_event(DivertedButtonsEvent((0x00C3,)), now=0.0)
    assert mouse.haptics.played == ["subtle_collision"]
    daemon.handle_event(
        RawMouseMoveEvent(150, 0), now=0.01
    )  # tick is suppressed by min_interval
    assert mouse.haptics.played == ["subtle_collision"]
    daemon.handle_event(DivertedButtonsEvent(()), now=0.02)
    assert mouse.haptics.played == ["subtle_collision", "damp_state_change"]
    assert runner.actions[0].source == "workspace_next"


def test_haptics_disabled_still_runs_actions():
    text = DEFAULT_CONFIG_TOML.replace(
        "enabled = true\nlevel = 60", "enabled = false\nlevel = 0", 1
    )
    daemon, mouse, runner = make_daemon(text)
    assert mouse.haptics.config.enabled is False
    daemon.handle_event(DivertedButtonsEvent((0x00C3,)), now=0.0)
    daemon.handle_event(DivertedButtonsEvent(()), now=0.01)
    assert mouse.haptics.played == []
    assert [action.source for action in runner.actions] == ["app_grid"]


def test_action_failure_is_logged_and_does_not_escape():
    runner = FakeRunner(error=UInputError("no /dev/uinput"))
    daemon, mouse, _ = make_daemon(runner=runner)
    daemon.handle_event(DivertedButtonsEvent((0x00C3,)), now=0.0)
    daemon.handle_event(DivertedButtonsEvent(()), now=0.01)  # must not raise
    assert mouse.haptics.played == ["subtle_collision", "damp_state_change"]


def test_unknown_controls_and_wheel_events_are_ignored():
    daemon, _, runner = make_daemon()
    daemon.handle_event(DivertedButtonsEvent((0x9999,)), now=0.0)
    daemon.handle_event(RawWheelEvent(1, 2, 3), now=0.01)
    daemon.handle_event(DivertedButtonsEvent(()), now=0.02)
    assert runner.actions == []


def test_step_decodes_device_notifications_through_the_real_controls_decoder():
    daemon, mouse, runner = make_daemon()
    press = report(
        0,
        (0x00C3).to_bytes(2, "big"),
        feature_index=7,
        device_index=1,
        software_id=0,
        long=True,
    )
    mouse.device.incoming.append(press)
    assert daemon.step(timeout=0) is True
    assert mouse.haptics.played == ["subtle_collision"]
    release = report(0, b"", feature_index=7, device_index=1, software_id=0, long=True)
    mouse.device.incoming.append(release)
    assert daemon.step(timeout=0) is True
    assert [action.source for action in runner.actions] == ["app_grid"]
    assert daemon.step(timeout=0) is False


def test_owned_runner_is_closed_on_shutdown():
    config = parse_config(DEFAULT_CONFIG_TOML)
    mouse = FakeMouse()
    daemon = Daemon(config, opener=lambda _device: mouse, runner=None)
    # Replace the internal runner with a probe before shutdown.
    fake_runner = FakeRunner()
    daemon._runner = fake_runner
    assert daemon.connect() is True
    daemon.shutdown()
    assert fake_runner.closed is True
