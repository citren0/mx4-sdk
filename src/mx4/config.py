"""TOML configuration for the gesture/haptic daemon."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .actions import BUILTINS, parse_action
from .errors import ActionError, ConfigError
from .features.haptics import parse_waveform, waveform_name

DEFAULT_CONFIG_TOML = """\
# MX Master 4 SDK daemon configuration.
# Create this file with `mx4 config init`, then edit and run `mx4 daemon`.
#
# Binding values:
#   built-in action name (see `mx4 actions`), e.g. "workspace_next"
#   "keys:KEY_LEFTMETA KEY_PAGEDOWN" or "keys:SUPER+PAGEDOWN"
#   "cmd:notify-send hello"
#   "none" or "" disables that binding.

[device]
# "auto" scans Logitech hidraw nodes; or pin a node such as "/dev/hidraw4".
path = "auto"
# "auto" tries direct Bluetooth (0xFF) then Bolt/Unifying slots 1..6.
# You can pin an integer 1..6 or 255.
index = "auto"
# HID++ software-ID nibble, 1..15.
software_id = 10

[haptics]
enabled = true
level = 60              # 0..100
power_save = false      # firmware battery-saving haptic mode
on_press = "subtle_collision"
on_gesture = "damp_state_change"
on_tick = ""            # optional tick while sliding between gesture regions
min_interval_ms = 120   # rate limit for generated feedback

[force]
# Sense Panel press threshold in device-specific raw units.
# 0 leaves the firmware value alone.
threshold = 0

[[controls]]
name = "gesture_button"
cid = 0x00c3
enabled = true
raw_xy = true
threshold = 100
hold_ms = 450
bindings = { tap = "app_grid", swipe_left = "workspace_prev", swipe_right = "workspace_next", swipe_up = "show_desktop", swipe_down = "minimize", hold = "none" }

[[controls]]
name = "sense_panel"
cid = 0x01a0
enabled = true
raw_xy = true
threshold = 100
hold_ms = 450
bindings = { tap = "overview", swipe_left = "workspace_prev", swipe_right = "workspace_next", swipe_up = "show_desktop", swipe_down = "minimize", hold = "none" }
"""

BINDING_KEYS = ("tap", "hold", "swipe_left", "swipe_right", "swipe_up", "swipe_down")
_TOP_LEVEL_KEYS = {"device", "haptics", "force", "controls"}
_DEVICE_KEYS = {"path", "index", "software_id"}
_HAPTIC_KEYS = {
    "enabled",
    "level",
    "power_save",
    "on_press",
    "on_gesture",
    "on_tick",
    "min_interval_ms",
}
_FORCE_KEYS = {"threshold"}
_CONTROL_KEYS = {"name", "cid", "enabled", "raw_xy", "threshold", "hold_ms", "bindings"}


@dataclass(frozen=True)
class DeviceConfig:
    path: str = "auto"
    index: int | None = None
    software_id: int = 10


@dataclass(frozen=True)
class HapticsConfig:
    enabled: bool = True
    level: int = 60
    power_save: bool = False
    on_press: str | None = "subtle_collision"
    on_gesture: str | None = "damp_state_change"
    on_tick: str | None = None
    min_interval_ms: int = 120


@dataclass(frozen=True)
class ForceConfig:
    threshold: int = 0


@dataclass(frozen=True)
class ControlConfig:
    name: str
    cid: int
    enabled: bool = True
    raw_xy: bool = True
    threshold: int = 100
    hold_ms: int = 450
    bindings: dict[str, str] = field(default_factory=dict)

    def action_for(self, key: str) -> str:
        return self.bindings.get(key, "none")


@dataclass(frozen=True)
class Config:
    device: DeviceConfig = field(default_factory=DeviceConfig)
    haptics: HapticsConfig = field(default_factory=HapticsConfig)
    force: ForceConfig = field(default_factory=ForceConfig)
    controls: tuple[ControlConfig, ...] = ()


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "mx4" / "config.toml"


def _unknown_keys(table: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ConfigError(f"unknown key(s) in {where}: {', '.join(unknown)}")


def _as_bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where} must be true or false")
    return value


def _as_int(value: Any, where: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise ConfigError(f"{where} must be an integer")
    if isinstance(value, str):
        try:
            value = int(value.strip(), 0)
        except ValueError:
            raise ConfigError(f"{where} must be an integer") from None
    if not isinstance(value, int):
        raise ConfigError(f"{where} must be an integer")
    if not minimum <= value <= maximum:
        raise ConfigError(f"{where} must be within {minimum}..{maximum}, got {value}")
    return value


def _optional_waveform(value: Any, where: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{where} must be a waveform name, number, or empty string")
    if not value.strip() or value.strip().lower() in {"none", "off"}:
        return None
    try:
        return waveform_name(parse_waveform(value)).lower()
    except ValueError as exc:
        raise ConfigError(f"{where}: {exc}") from None


def _parse_device(raw: dict[str, Any]) -> DeviceConfig:
    _unknown_keys(raw, _DEVICE_KEYS, "[device]")
    path = raw.get("path", "auto")
    if not isinstance(path, str) or not path.strip():
        raise ConfigError("device.path must be a non-empty string or 'auto'")
    raw_index = raw.get("index", "auto")
    if raw_index is None or (
        isinstance(raw_index, str) and raw_index.strip().lower() == "auto"
    ):
        index = None
    else:
        index = _as_int(raw_index, "device.index", 0, 255)
    software_id = _as_int(raw.get("software_id", 10), "device.software_id", 1, 15)
    return DeviceConfig(path=path.strip(), index=index, software_id=software_id)


def _parse_haptics(raw: dict[str, Any]) -> HapticsConfig:
    _unknown_keys(raw, _HAPTIC_KEYS, "[haptics]")
    return HapticsConfig(
        enabled=_as_bool(raw.get("enabled", True), "haptics.enabled"),
        level=_as_int(raw.get("level", 60), "haptics.level", 0, 100),
        power_save=_as_bool(raw.get("power_save", False), "haptics.power_save"),
        on_press=_optional_waveform(
            raw.get("on_press", "subtle_collision"), "haptics.on_press"
        ),
        on_gesture=_optional_waveform(
            raw.get("on_gesture", "damp_state_change"), "haptics.on_gesture"
        ),
        on_tick=_optional_waveform(raw.get("on_tick", None), "haptics.on_tick"),
        min_interval_ms=_as_int(
            raw.get("min_interval_ms", 120), "haptics.min_interval_ms", 0, 60_000
        ),
    )


def _parse_force(raw: dict[str, Any]) -> ForceConfig:
    _unknown_keys(raw, _FORCE_KEYS, "[force]")
    return ForceConfig(
        threshold=_as_int(raw.get("threshold", 0), "force.threshold", 0, 0xFFFF)
    )


def _parse_control(raw: Any, position: int) -> ControlConfig:
    where = f"controls[{position}]"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be a table")
    _unknown_keys(raw, _CONTROL_KEYS, where)
    if "cid" not in raw:
        raise ConfigError(f"{where}.cid is required")
    cid = _as_int(raw["cid"], f"{where}.cid", 0, 0xFFFF)
    if cid == 0:
        raise ConfigError(f"{where}.cid cannot be zero")
    name = raw.get("name", f"control_{cid:04x}")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"{where}.name must be a non-empty string")
    raw_bindings = raw.get("bindings", {})
    if not isinstance(raw_bindings, dict):
        raise ConfigError(
            f"{where}.bindings must be a table mapping gesture keys to actions"
        )
    bad_keys = sorted(set(raw_bindings) - set(BINDING_KEYS))
    if bad_keys:
        raise ConfigError(
            f"{where}.bindings has unknown key(s): {', '.join(bad_keys)}; "
            f"allowed: {', '.join(BINDING_KEYS)}"
        )
    bindings: dict[str, str] = {}
    for gesture_key, action_value in raw_bindings.items():
        if not isinstance(action_value, str):
            raise ConfigError(f"{where}.bindings.{gesture_key} must be a string")
        try:
            parse_action(action_value)
        except ActionError as exc:
            raise ConfigError(f"{where}.bindings.{gesture_key}: {exc}") from None
        bindings[gesture_key] = action_value
    return ControlConfig(
        name=name.strip(),
        cid=cid,
        enabled=_as_bool(raw.get("enabled", True), f"{where}.enabled"),
        raw_xy=_as_bool(raw.get("raw_xy", True), f"{where}.raw_xy"),
        threshold=_as_int(raw.get("threshold", 100), f"{where}.threshold", 1, 100_000),
        hold_ms=_as_int(raw.get("hold_ms", 450), f"{where}.hold_ms", 0, 60_000),
        bindings=bindings,
    )


def parse_config(text: str) -> Config:
    """Parse and validate a complete TOML configuration string."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML: {exc}") from None
    _unknown_keys(data, _TOP_LEVEL_KEYS, "top level")
    device = _parse_device(data.get("device", {}))
    haptics = _parse_haptics(data.get("haptics", {}))
    force = _parse_force(data.get("force", {}))
    raw_controls = data.get("controls", None)
    if raw_controls is None:
        # A partial config that only customizes haptics/device keeps the
        # default gesture and Sense Panel bindings.
        defaults = parse_config(DEFAULT_CONFIG_TOML)
        controls = defaults.controls
    else:
        if not isinstance(raw_controls, list):
            raise ConfigError("[[controls]] must be an array of tables")
        controls = tuple(
            _parse_control(entry, i) for i, entry in enumerate(raw_controls)
        )
        cids = [control.cid for control in controls]
        duplicates = sorted({cid for cid in cids if cids.count(cid) > 1})
        if duplicates:
            raise ConfigError(
                "duplicate control CID(s): "
                + ", ".join(f"0x{cid:04x}" for cid in duplicates)
            )
        names = [control.name for control in controls]
        duplicate_names = sorted({name for name in names if names.count(name) > 1})
        if duplicate_names:
            raise ConfigError(
                "duplicate control name(s): " + ", ".join(duplicate_names)
            )
    return Config(device=device, haptics=haptics, force=force, controls=controls)


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Load ``path`` (default ``~/.config/mx4/config.toml``).

    A missing default file means "use defaults"; a missing explicitly-named
    file is an error so a typo in ``--config`` is not silently ignored.
    """
    explicit = path is not None
    config_path = Path(path).expanduser() if explicit else default_config_path()
    try:
        text = config_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if explicit:
            raise ConfigError(f"config file not found: {config_path}") from None
        return parse_config(DEFAULT_CONFIG_TOML)
    except OSError as exc:
        raise ConfigError(f"cannot read {config_path}: {exc}") from exc
    return parse_config(text)


def write_default_config(
    path: str | os.PathLike[str] | None = None, *, force: bool = False
) -> Path:
    config_path = Path(path).expanduser() if path is not None else default_config_path()
    if config_path.exists() and not force:
        raise ConfigError(f"{config_path} already exists (use --force to overwrite)")
    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot write {config_path}: {exc}") from exc
    return config_path


def builtin_action_names() -> tuple[str, ...]:
    return tuple(sorted(BUILTINS))
