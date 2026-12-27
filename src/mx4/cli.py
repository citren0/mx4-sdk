"""Command line interface for the MX Master 4 SDK.

`mx4` covers device discovery, protocol probing, haptic playback, force
threshold tuning, control inspection, gesture watching, and running the
gesture + haptic daemon.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .actions import BUILTINS, KEY_CODES, key_code
from .config import (
    DEFAULT_CONFIG_TOML,
    Config,
    default_config_path,
    load_config,
    write_default_config,
)
from .daemon import Daemon
from .device import FeatureEntry
from .errors import MX4Error, PermissionDenied
from .features.controls import (
    ControlId,
    ControlReporting,
    ControlsEvent,
    DivertedButtonsEvent,
    RawMouseMoveEvent,
)
from .features.haptics import (
    WAVEFORMS,
    parse_waveform,
    waveform_name,
)
from .gestures import (
    GestureDirectionChange,
    GestureEnd,
    GestureRecognizer,
)
from .mouse import MX4
from .transport import list_hidpp_nodes

FEATURE_NAMES: dict[int, str] = {
    0x0000: "Root",
    0x0001: "FeatureSet",
    0x0003: "DeviceInformation",
    0x0005: "DeviceName",
    0x0007: "DeviceFriendlyName",
    0x1004: "UnifiedBattery",
    0x1814: "ChangeHost",
    0x1815: "HostsInfo",
    0x19B0: "HapticFeedback",
    0x19C0: "ForceSensingButton",
    0x1B04: "ReprogControlsV4",
    0x1D4B: "WirelessDeviceStatus",
    0x2111: "SmartShiftEnhanced",
    0x2121: "HiResWheel",
    0x2150: "Thumbwheel",
    0x2201: "AdjustableDpi",
}


# -- shared helpers -----------------------------------------------------------


def _int_auto(value: str) -> int:
    try:
        return int(value, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"expected an integer (decimal or 0x hex), got {value!r}"
        ) from None


def _add_device_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--path", default="auto", help="hidraw node, or 'auto' (default)"
    )
    parser.add_argument(
        "--index",
        type=_int_auto,
        default=None,
        help="HID++ device index: 255 direct, 1..6 receiver slot; default auto",
    )
    parser.add_argument(
        "--software-id", type=_int_auto, default=10, help=argparse.SUPPRESS
    )


def _open(args: argparse.Namespace) -> MX4:
    return MX4.open(
        path=args.path,
        device_index=args.index,
        software_id=args.software_id,
    )


def _json_default(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex(" ")
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    raise TypeError(f"object of type {type(value).__name__} is not JSON serializable")


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=_json_default))


def _attempt(function: Callable[[], Any]) -> tuple[Any, str | None]:
    try:
        return function(), None
    except (MX4Error, OSError, ValueError) as exc:
        return None, str(exc)


def _hex_bytes(value: bytes) -> str:
    return value.hex(" ")


def _timestamp() -> str:
    now = time.time()
    return (
        time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}"
    )


# -- status, features, probe --------------------------------------------------


def cmd_status(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        name, name_err = _attempt(mouse.name)
        info, info_err = _attempt(mouse.device_information.info)
        battery, battery_err = _attempt(mouse.battery)
        haptic, haptic_err = _attempt(mouse.haptics.configuration)
        caps, caps_err = _attempt(mouse.haptics.capabilities)
        force_info, force_err = None, None
        try:
            count = mouse.force.count()
            if count:
                force_info, force_err = _attempt(lambda: mouse.force.info(0))
        except (MX4Error, OSError, ValueError) as exc:
            force_err = str(exc)
        control_list, controls_err = _attempt(mouse.controls.list_controls)
        result = {
            "path": mouse.path,
            "device_index": mouse.device_index,
            "software_id": mouse.device.software_id,
            "name": name,
            "model_id": info.primary_model_id if info else None,
            "battery": dataclasses.asdict(battery) if battery else None,
            "battery_text": battery.charging_name if battery else None,
            "haptics": {
                "enabled": haptic.enabled if haptic else None,
                "intensity": haptic.intensity if haptic else None,
                "power_save": haptic.power_save if haptic else None,
                "supported_waveforms": len(caps.supported) if caps else None,
            },
            "force": dataclasses.asdict(force_info) if force_info else None,
            "controls": [
                {"cid": item.cid, "name": item.name, "task_id": item.task_id}
                for item in (control_list or [])
            ],
            "errors": {
                key: value
                for key, value in {
                    "name": name_err,
                    "device_info": info_err,
                    "battery": battery_err,
                    "haptics": haptic_err or caps_err,
                    "force": force_err,
                    "controls": controls_err,
                }.items()
                if value
            },
        }
        if args.json:
            _print_json(result)
            return 0
        print(name or "Logitech MX Master 4")
        print(
            f"  transport : {mouse.path} (device index {mouse.device_index:#04x}, software id {mouse.device.software_id})"
        )
        model = (
            f"0x{info.primary_model_id:04x}"
            if info and info.primary_model_id
            else "unknown"
        )
        print(f"  model     : {model}")
        if battery:
            print(
                f"  battery   : {battery.percent}% ({battery.level_name}, {battery.charging_name})"
            )
        else:
            print(f"  battery   : unavailable ({battery_err})")
        if haptic:
            waves = f", {len(caps.supported)} waveforms" if caps else ""
            print(
                f"  haptics   : {'on' if haptic.enabled else 'off'}, level {haptic.intensity}/100, "
                f"power save {'on' if haptic.power_save else 'off'}{waves}"
            )
        else:
            print(f"  haptics   : unavailable ({haptic_err})")
        if force_info:
            print(
                f"  force     : threshold {force_info.current} "
                f"(range {force_info.minimum}..{force_info.maximum}, default {force_info.default})"
            )
        elif force_err:
            print(f"  force     : unavailable ({force_err})")
        if control_list is not None:
            shown = ", ".join(f"0x{item.cid:04x} {item.name}" for item in control_list)
            print(f"  controls  : {len(control_list)} exposed ({shown})")
        else:
            print(f"  controls  : unavailable ({controls_err})")
    return 0


def cmd_features(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        entries = mouse.device.feature_table()
    rows = [
        {"index": 0, "feature_id": 0x0000, "version": 0, "name": "Root"},
        *(
            {
                "index": entry.index,
                "feature_id": entry.feature_id,
                "version": entry.version,
                "name": FEATURE_NAMES.get(entry.feature_id, "?"),
            }
            for entry in entries
        ),
    ]
    if args.json:
        _print_json(rows)
        return 0
    print(f"{'idx':>4}  {'feature':<8}  {'ver':>3}  name")
    for row in rows:
        print(
            f"{row['index']:>4}  0x{row['feature_id']:04x}    {row['version']:>3}  {row['name']}"
        )
    print(f"\n{len(rows) - 1} features reported by FeatureSet (plus Root at index 0)")
    return 0


def _serialize_feature(entry: FeatureEntry) -> dict[str, Any]:
    return {
        "index": entry.index,
        "feature_id": entry.feature_id,
        "version": entry.version,
        "name": FEATURE_NAMES.get(entry.feature_id, "?"),
    }


def cmd_probe(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        features = mouse.device.feature_table()
        info, info_err = _attempt(mouse.device_information.info)
        name, name_err = _attempt(mouse.name)
        battery, battery_err = _attempt(mouse.battery)
        haptic_config, config_err = _attempt(mouse.haptics.configuration)
        haptic_caps, caps_err = _attempt(mouse.haptics.capabilities)
        haptic_status, status_err = _attempt(mouse.haptics.status)
        fabrics, force_err = None, None
        try:
            force_count = mouse.force.count()
            fabrics = []
            for index in range(force_count):
                button, error = _attempt(lambda index=index: mouse.force.info(index))
                fabrics.append(
                    {
                        "info": dataclasses.asdict(button) if button else None,
                        "error": error,
                    }
                )
        except (MX4Error, OSError, ValueError) as exc:
            force_err = str(exc)
            force_count = 0
        controls: list[dict[str, Any]] = []
        controls_err = None
        try:
            for index in range(mouse.controls.count()):
                control_info = mouse.controls.info(index)
                reporting, reporting_err = _attempt(
                    lambda cid=control_info.cid: mouse.controls.get_reporting(cid)
                )
                controls.append(
                    {
                        "info": {
                            "cid": control_info.cid,
                            "name": control_info.name,
                            "task_id": control_info.task_id,
                            "flags": int(control_info.flags),
                            "flags_hex": f"0x{int(control_info.flags):04x}",
                            "position": control_info.position,
                            "group": control_info.group,
                            "group_mask": control_info.group_mask,
                            "divertable": control_info.divertable,
                            "raw_xy": control_info.supports_raw_xy,
                            "force_raw_xy": control_info.supports_force_raw_xy,
                            "raw_wheel": control_info.supports_raw_wheel,
                        },
                        "reporting": dataclasses.asdict(reporting)
                        if reporting
                        else None,
                        "reporting_error": reporting_err,
                    }
                )
        except (MX4Error, OSError, ValueError) as exc:
            controls_err = str(exc)

        firmware = []
        if info is not None:
            for entity_index in range(info.entity_count):
                firmware_info, firmware_err = _attempt(
                    lambda i=entity_index: mouse.device_information.firmware(i)
                )
                firmware.append(
                    {
                        "entity": entity_index,
                        "info": dataclasses.asdict(firmware_info)
                        if firmware_info
                        else None,
                        "error": firmware_err,
                    }
                )
        protocol = mouse.device.protocol_version
        result: dict[str, Any] = {
            "path": mouse.path,
            "device_index": mouse.device_index,
            "software_id": mouse.device.software_id,
            "protocol_version": f"{protocol[0]}.{protocol[1]}" if protocol else None,
            "name": name,
            "name_error": name_err,
            "device_information": dataclasses.asdict(info) if info else None,
            "device_information_error": info_err,
            "firmware": firmware,
            "battery": dataclasses.asdict(battery) if battery else None,
            "battery_error": battery_err,
            "features": [_serialize_feature(entry) for entry in features],
            "haptics": {
                "capabilities": {
                    "raw": _hex_bytes(haptic_caps.raw) if haptic_caps else None,
                    "unknown_prefix": _hex_bytes(haptic_caps.unknown_prefix)
                    if haptic_caps
                    else None,
                    "waveform_mask": f"0x{haptic_caps.waveform_mask:08x}"
                    if haptic_caps
                    else None,
                    "advertised_ids": list(haptic_caps.advertised_ids)
                    if haptic_caps
                    else None,
                    "supported": [
                        waveform_name(waveform) for waveform in haptic_caps.supported
                    ]
                    if haptic_caps
                    else None,
                },
                "capabilities_error": caps_err,
                "config": dataclasses.asdict(haptic_config) if haptic_config else None,
                "config_error": config_err,
                "status": {
                    "raw_status": haptic_status.raw_status,
                    "ready": haptic_status.ready,
                    "raw": _hex_bytes(haptic_status.raw),
                }
                if haptic_status
                else None,
                "status_error": status_err,
            },
            "force": {
                "count": force_count,
                "buttons": fabrics,
                "error": force_err,
            },
            "controls": controls,
            "controls_error": controls_err,
        }
    if args.json:
        _print_json(result)
        return 0
    print("MX Master 4 probe")
    print(
        f"  transport : {result['path']} index {result['device_index']:#04x} software {result['software_id']}"
    )
    print(f"  protocol  : HID++ {result['protocol_version'] or 'unknown'} (from ping)")
    print(
        f"  name      : {result['name'] or 'unavailable'} ({result['name_error'] or 'ok'})"
    )
    if info:
        print(
            f"  unit id   : {info.unit_id_hex}  model ids: {[f'0x{x:04x}' for x in info.model_ids]}"
        )
        print(
            f"  entities  : {info.entity_count}  transport flags: {info.transport:#04x}"
        )
    else:
        print(f"  device info: unavailable ({info_err})")
    for entry in firmware:
        item = entry["info"]
        if item:
            print(
                f"  firmware[{entry['entity']}] : type {item['entity_type']} {item['version_string']} "
                f"active={item['active']} pid={item['transport_pid']}"
            )
    if battery:
        print(
            f"  battery   : {battery.percent}% {battery.level_name}, {battery.charging_name}"
        )
    print(f"  features  : {len(features)} entries")
    for feature in features:
        print(
            f"    {feature.index:>2}  0x{feature.feature_id:04x}  v{feature.version}  {FEATURE_NAMES.get(feature.feature_id, '?')}"
        )
    if haptic_caps:
        print(
            f"  haptics   : caps {_hex_bytes(haptic_caps.raw[:8])} mask 0x{haptic_caps.waveform_mask:08x} "
            f"ids {list(haptic_caps.advertised_ids)}"
        )
    if haptic_config:
        print(
            f"              config flags=0x{haptic_config.flags:02x} enabled={haptic_config.enabled} "
            f"power_save={haptic_config.power_save} intensity={haptic_config.intensity} "
            f"levels={haptic_config.level_count} step={haptic_config.level_step}"
        )
    if haptic_status:
        print(
            f"              status raw_status={haptic_status.raw_status} ready={haptic_status.ready}"
        )
    if fabrics:
        for entry in fabrics:
            button = entry["info"]
            if button:
                print(
                    f"  force[{button['index']}]  : capabilities=0x{button['capabilities']:04x} "
                    f"changeable={bool(button['capabilities'] & 1)} current={button['current']} "
                    f"range={button['minimum']}..{button['maximum']} default={button['default']}"
                )
    for entry in controls:
        item = entry["info"]
        print(
            f"  control {item['cid']:#06x} {item['name']}: task=0x{item['task_id']:04x} "
            f"flags=0x{item['flags']:04x} divert={item['divertable']} raw_xy={item['raw_xy']}"
        )
        reporting = entry["reporting"]
        if reporting:
            print(
                f"      reporting: diverted={reporting['diverted']} raw_xy={reporting['raw_xy']} "
                f"persistent={reporting['persistently_diverted']} remap={reporting['remap']}"
            )
        elif entry["reporting_error"]:
            print(f"      reporting: error: {entry['reporting_error']}")
    if controls_err:
        print(f"  controls  : error: {controls_err}")
    return 0


# -- haptics ------------------------------------------------------------------


def _print_haptic_config(config: Any) -> None:
    print(
        f"haptics: {'enabled' if config.enabled else 'disabled'}, level {config.intensity}/100, "
        f"power save {'on' if config.power_save else 'off'} "
        f"(flags 0x{config.flags:02x}, levels {config.level_count}, step {config.level_step})"
    )


def cmd_haptic_status(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        config, config_err = _attempt(mouse.haptics.configuration)
        caps, caps_err = _attempt(mouse.haptics.capabilities)
        status, status_err = _attempt(mouse.haptics.status)
    result = {
        "config": dataclasses.asdict(config) if config else None,
        "config_error": config_err,
        "capabilities": {
            "raw": _hex_bytes(caps.raw) if caps else None,
            "waveform_mask": f"0x{caps.waveform_mask:08x}" if caps else None,
            "advertised_ids": list(caps.advertised_ids) if caps else None,
            "supported": [waveform_name(waveform) for waveform in caps.supported]
            if caps
            else None,
        }
        if caps
        else None,
        "capabilities_error": caps_err,
        "status": {
            "raw_status": status.raw_status,
            "ready": status.ready,
            "raw": _hex_bytes(status.raw),
        }
        if status
        else None,
        "status_error": status_err,
    }
    if args.json:
        _print_json(result)
        return 0
    if config:
        _print_haptic_config(config)
    else:
        print(f"haptics: config unavailable ({config_err})")
    if caps:
        print(
            f"capabilities: {_hex_bytes(caps.raw)} (mask 0x{caps.waveform_mask:08x}, "
            f"{len(caps.supported)} known waveforms, ids {list(caps.advertised_ids)})"
        )
    else:
        print(f"capabilities: unavailable ({caps_err})")
    if status:
        print(
            f"engine status: raw {status.raw_status} ({'ready' if status.ready else 'not ready'}) "
            f"[{_hex_bytes(status.raw)}]"
        )
    else:
        print(f"engine status: unavailable ({status_err})")
    return 0


def cmd_haptic_waveforms(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        caps = mouse.haptics.capabilities()
    rows = []
    for waveform in WAVEFORMS:
        described = bool(caps.supports(waveform))
        rows.append(
            {
                "id": int(waveform),
                "hex": f"0x{int(waveform):02x}",
                "name": waveform_name(waveform),
                "supported": described,
            }
        )
    unknown = sorted(
        set(caps.advertised_ids) - {int(waveform) for waveform in WAVEFORMS}
    )
    if args.json:
        _print_json(
            {
                "waveforms": rows,
                "unknown_advertised_ids": unknown,
                "raw_mask": caps.waveform_mask,
            }
        )
        return 0
    print(f"{'id':>4}  {'hex':<4}  {'supported':<9}  name")
    for row in rows:
        print(
            f"{row['id']:>4}  {row['hex']:<4}  {'yes' if row['supported'] else 'no':<9}  {row['name']}"
        )
    for waveform_id in unknown:
        print(f"{waveform_id:>4}  {waveform_id:#04x}  {'yes':<9}  UNKNOWN")
    print(f"\nadvertised waveform mask: 0x{caps.waveform_mask:08x}")
    return 0


def cmd_haptic_play(args: argparse.Namespace) -> int:
    try:
        waveform = parse_waveform(args.waveform)
    except ValueError as exc:
        print(f"mx4: {exc}", file=sys.stderr)
        return 2
    with _open(args) as mouse:
        mouse.haptics.play(waveform, repeat=args.repeat, delay=args.delay)
    if args.json:
        _print_json(
            {
                "played": waveform_name(waveform),
                "id": int(waveform),
                "repeat": args.repeat,
            }
        )
    else:
        print(
            f"played {waveform_name(waveform)} (0x{int(waveform):02x}) x{args.repeat}"
        )
    return 0


def cmd_haptic_demo(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        caps = mouse.haptics.capabilities()
        waveforms = list(caps.supported) or list(WAVEFORMS)
        if not args.json:
            print(
                f"Playing {len(waveforms)} waveforms — hold the mouse so you can feel them."
            )
        for waveform in waveforms:
            if not args.json:
                print(
                    f"  {int(waveform):>2} 0x{int(waveform):02x} {waveform_name(waveform)}",
                    flush=True,
                )
            mouse.haptics.play(waveform)
            time.sleep(max(0.0, args.delay))
    if args.json:
        _print_json({"played": [waveform_name(waveform) for waveform in waveforms]})
    return 0


def cmd_haptic_config(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        if args.enabled is None and args.power_save is None and args.intensity is None:
            config = mouse.haptics.configuration()
        else:
            config = mouse.haptics.set_configuration(
                enabled=args.enabled,
                power_save=args.power_save,
                intensity=args.intensity,
            )
    if args.json:
        _print_json(dataclasses.asdict(config))
    else:
        _print_haptic_config(config)
    return 0


def cmd_haptic_level(args: argparse.Namespace) -> int:
    if not 0 <= args.value <= 100:
        print("mx4: level must be within 0..100", file=sys.stderr)
        return 2
    with _open(args) as mouse:
        if args.value == 0:
            config = mouse.haptics.set_configuration(enabled=False)
        else:
            config = mouse.haptics.set_configuration(enabled=True, intensity=args.value)
    if args.json:
        _print_json(dataclasses.asdict(config))
    else:
        _print_haptic_config(config)
    return 0


def cmd_haptic_enable(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        config = mouse.haptics.set_configuration(enabled=args.enabled)
    if args.json:
        _print_json(dataclasses.asdict(config))
    else:
        _print_haptic_config(config)
    return 0


# -- force --------------------------------------------------------------------


def cmd_force_show(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        count = mouse.force.count()
        buttons = [mouse.force.info(index) for index in range(count)]
    if args.json:
        _print_json(
            {
                "count": count,
                "buttons": [dataclasses.asdict(button) for button in buttons],
            }
        )
        return 0
    print(f"{count} force button(s)")
    for button in buttons:
        print(
            f"  button {button.index}: current={button.current} range={button.minimum}..{button.maximum} "
            f"default={button.default} changeable={button.changeable} capabilities=0x{button.capabilities:04x}"
        )
    return 0


def cmd_force_set(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        actual = mouse.force.set_threshold(args.value, args.button)
    if args.json:
        _print_json({"button": args.button, "requested": args.value, "current": actual})
    else:
        print(
            f"force button {args.button}: requested {args.value}, device reports {actual}"
        )
    return 0


# -- controls -----------------------------------------------------------------


def cmd_controls_list(args: argparse.Namespace) -> int:
    with _open(args) as mouse:
        controls = mouse.controls.list_controls()
    if args.json:
        _print_json(
            [
                {
                    "cid": item.cid,
                    "name": item.name,
                    "task_id": item.task_id,
                    "flags": int(item.flags),
                    "divertable": item.divertable,
                    "raw_xy": item.supports_raw_xy,
                }
                for item in controls
            ]
        )
        return 0
    print(f"{'cid':<6}  {'name':<20}  {'task':<6}  {'flags':<6}  cap")
    for item in controls:
        caps = []
        if item.divertable:
            caps.append("divert")
        if item.supports_raw_xy:
            caps.append("raw_xy")
        if item.supports_force_raw_xy:
            caps.append("force_raw_xy")
        if item.supports_raw_wheel:
            caps.append("raw_wheel")
        print(
            f"0x{item.cid:04x}  {item.name:<20}  0x{item.task_id:04x}  0x{int(item.flags):04x}  "
            f"{','.join(caps) or 'none'}"
        )
    return 0


def cmd_controls_show(args: argparse.Namespace) -> int:
    cid = args.cid
    with _open(args) as mouse:
        index = None
        for candidate in range(mouse.controls.count()):
            info = mouse.controls.info(candidate)
            if info.cid == cid:
                index = candidate
                break
        if index is None:
            print(
                f"mx4: control 0x{cid:04x} is not in the device's control table",
                file=sys.stderr,
            )
            return 1
        info = mouse.controls.info(index)
        reporting, error = _attempt(lambda: mouse.controls.get_reporting(cid))
    payload = {
        "cid": info.cid,
        "name": info.name,
        "task_id": info.task_id,
        "flags": int(info.flags),
        "flags_hex": f"0x{int(info.flags):04x}",
        "position": info.position,
        "group": info.group,
        "group_mask": info.group_mask,
        "divertable": info.divertable,
        "raw_xy": info.supports_raw_xy,
        "force_raw_xy": info.supports_force_raw_xy,
        "raw_wheel": info.supports_raw_wheel,
        "reporting": dataclasses.asdict(reporting) if reporting else None,
        "reporting_error": error,
    }
    if args.json:
        _print_json(payload)
        return 0
    print(f"control 0x{info.cid:04x} ({info.name})")
    print(f"  task id   : 0x{info.task_id:04x}")
    print(f"  flags     : 0x{int(info.flags):04x}")
    print(
        f"  position  : {info.position}, group {info.group}, group mask 0x{info.group_mask:02x}"
    )
    print(
        f"  capabilities: divertable={info.divertable} raw_xy={info.supports_raw_xy} "
        f"force_raw_xy={info.supports_force_raw_xy} raw_wheel={info.supports_raw_wheel}"
    )
    if reporting:
        print(
            f"  reporting : diverted={reporting.diverted} raw_xy={reporting.raw_xy} "
            f"persistently_diverted={reporting.persistently_diverted} "
            f"force_raw_xy={reporting.force_raw_xy} remap={reporting.remap} "
            f"raw_wheel={reporting.raw_wheel}"
        )
    else:
        print(f"  reporting : unavailable ({error})")
    return 0


# -- watch --------------------------------------------------------------------


def _decode_control_event_for_watch(mouse: MX4, report: Any) -> ControlsEvent | None:
    return mouse.controls.decode_event(report)


def cmd_watch(args: argparse.Namespace) -> int:
    cids = args.cid or [int(ControlId.GESTURE), int(ControlId.SENSE_PANEL)]
    with _open(args) as mouse:
        table = {info.cid: info for info in mouse.controls.list_controls()}
        recognizers: dict[int, GestureRecognizer] = {}
        raw_enabled: dict[int, bool] = {}
        saved: dict[int, ControlReporting] = {}
        try:
            for cid in cids:
                info = table.get(cid)
                if info is None:
                    print(
                        f"mx4: control 0x{cid:04x} is not exposed by this device",
                        file=sys.stderr,
                    )
                    continue
                if not info.divertable:
                    print(
                        f"mx4: control 0x{cid:04x} is not divertable", file=sys.stderr
                    )
                    continue
                want_raw = (not args.no_raw_xy) and info.supports_raw_xy
                saved[cid] = mouse.controls.get_reporting(cid)
                readback = mouse.controls.divert(cid, enabled=True, raw_xy=want_raw)
                if not readback.diverted:
                    print(f"mx4: control 0x{cid:04x} did not divert", file=sys.stderr)
                    continue
                recognizers[cid] = GestureRecognizer(
                    threshold=args.threshold,
                    hold_ms=args.hold_ms,
                    names={cid: info.name},
                )
                raw_enabled[cid] = want_raw
                print(
                    f"watching 0x{cid:04x} {info.name} (raw_xy={'on' if want_raw else 'off'}; "
                    "Ctrl+C to stop)"
                )
            if not recognizers:
                return 1
            pressed: set[int] = set()
            deadline = time.monotonic() + args.duration if args.duration else None
            print("Press the mouse button(s) now.")
            try:
                while deadline is None or time.monotonic() < deadline:
                    timeout = 0.25
                    if deadline is not None:
                        timeout = max(0.0, min(timeout, deadline - time.monotonic()))
                    reports = mouse.device.read_notifications(timeout=timeout)
                    if not reports:
                        continue
                    now = time.monotonic()
                    for report in reports:
                        event = mouse.controls.decode_event(report)
                        if event is None:
                            continue
                        if isinstance(event, DivertedButtonsEvent):
                            our_down = {cid for cid in event.cids if cid in recognizers}
                            for cid in sorted(our_down - pressed):
                                name = table[cid].name
                                print(f"[{_timestamp()}] {name} pressed", flush=True)
                                recognizers[cid].press(cid, now=now)
                            for cid in sorted(pressed - our_down):
                                name = table[cid].name
                                for signal_ in recognizers[cid].release(cid, now=now):
                                    if isinstance(signal_, GestureEnd):
                                        print(
                                            f"[{_timestamp()}] {name}: {signal_.key} "
                                            f"(dx={signal_.dx}, dy={signal_.dy}, {signal_.duration_ms:.0f} ms)",
                                            flush=True,
                                        )
                            pressed = our_down
                        elif isinstance(event, RawMouseMoveEvent):
                            for cid in sorted(pressed):
                                if not raw_enabled.get(cid):
                                    continue
                                for signal_ in recognizers[cid].move(
                                    cid, event.dx, event.dy, now=now
                                ):
                                    if isinstance(signal_, GestureDirectionChange):
                                        print(
                                            f"[{_timestamp()}] {table[cid].name}: direction {signal_.direction} "
                                            f"(dx={signal_.dx}, dy={signal_.dy})",
                                            flush=True,
                                        )
            except KeyboardInterrupt:
                print("\nstopping")
        finally:
            for cid, reporting in saved.items():
                try:
                    mouse.controls.restore(reporting)
                except (MX4Error, OSError) as exc:
                    print(
                        f"mx4: could not restore control 0x{cid:04x}: {exc}",
                        file=sys.stderr,
                    )
    return 0


# -- actions / config / doctor / daemon --------------------------------------


def cmd_actions(args: argparse.Namespace) -> int:
    rows = [
        {
            "name": name,
            "keys": list(keys),
            "codes": [key_code(key) for key in keys],
        }
        for name, keys in sorted(BUILTINS.items())
    ]
    if args.json:
        _print_json(rows)
        return 0
    print("Built-in actions (use these names in config 'bindings'):\n")
    for row in rows:
        print(f"  {row['name']:<18} {' + '.join(row['keys'])}")
    print(
        "\nCustom actions: 'keys:KEY_LEFTMETA KEY_PAGEDOWN' or 'cmd:notify-send hello'"
    )
    print(
        f"Known key names: {len(KEY_CODES)} in total; e.g. KEY_LEFTMETA, KEY_PAGEUP, KEY_A, KEY_VOLUMEUP."
    )
    return 0


def cmd_config_path(args: argparse.Namespace) -> int:
    print(default_config_path())
    return 0


def cmd_config_init(args: argparse.Namespace) -> int:
    path = write_default_config(args.path, force=args.force)
    print(f"wrote {path}")
    return 0


def cmd_config_default(args: argparse.Namespace) -> int:
    print(DEFAULT_CONFIG_TOML, end="")
    return 0


def _config_dict(config: Config) -> dict[str, Any]:
    return {
        "device": dataclasses.asdict(config.device),
        "haptics": dataclasses.asdict(config.haptics),
        "force": dataclasses.asdict(config.force),
        "controls": [dataclasses.asdict(control) for control in config.controls],
    }


def cmd_config_show(args: argparse.Namespace) -> int:
    path = Path(args.config).expanduser() if args.config else default_config_path()
    config = load_config(args.config)
    payload = {
        "path": str(path),
        "exists": path.exists(),
        "config": _config_dict(config),
    }
    if args.json:
        _print_json(payload)
        return 0
    print(
        f"config: {path} ({'found' if path.exists() else 'not found, using defaults'})"
    )
    print(
        f"[device] path={config.device.path} index={config.device.index if config.device.index is not None else 'auto'} software_id={config.device.software_id}"
    )
    print(
        f"[haptics] enabled={config.haptics.enabled} level={config.haptics.level} "
        f"power_save={config.haptics.power_save} on_press={config.haptics.on_press} "
        f"on_gesture={config.haptics.on_gesture} on_tick={config.haptics.on_tick} "
        f"min_interval_ms={config.haptics.min_interval_ms}"
    )
    print(f"[force] threshold={config.force.threshold}")
    for control in config.controls:
        state = "enabled" if control.enabled else "disabled"
        print(
            f"[[controls]] {control.name} cid=0x{control.cid:04x} {state} raw_xy={control.raw_xy} "
            f"threshold={control.threshold} hold_ms={control.hold_ms}"
        )
        for key in (
            "tap",
            "hold",
            "swipe_left",
            "swipe_right",
            "swipe_up",
            "swipe_down",
        ):
            if key in control.bindings:
                print(f"    {key:<12} = {control.bindings[key]!r}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    checks: list[dict[str, Any]] = []
    checks.append(
        {
            "name": "python",
            "ok": sys.version_info >= (3, 11),
            "required": True,
            "detail": sys.version.split()[0],
        }
    )
    uinput = Path("/dev/uinput")
    uinput_ok = uinput.exists() and os.access(uinput, os.R_OK | os.W_OK)
    checks.append(
        {
            "name": "uinput",
            "ok": uinput_ok,
            "required": True,
            "detail": f"{uinput} {'writable' if uinput_ok else 'missing or not writable'}",
        }
    )
    nodes = list_hidpp_nodes()
    checks.append(
        {
            "name": "hidpp nodes",
            "ok": bool(nodes),
            "required": True,
            "detail": ", ".join(f"{node.path} ({node.name})" for node in nodes)
            or "none found",
        }
    )
    udev_rules = sorted(
        str(path)
        for directory in (
            Path("/etc/udev/rules.d"),
            Path("/usr/lib/udev/rules.d"),
            Path("/lib/udev/rules.d"),
        )
        if directory.is_dir()
        for path in directory.glob("*mx4*.rules")
    )
    checks.append(
        {
            "name": "udev rule",
            "ok": bool(udev_rules),
            "required": False,
            "detail": ", ".join(udev_rules)
            if udev_rules
            else "no *mx4*.rules found (recommended, not required if permissions are granted another way)",
        }
    )
    device_info: dict[str, Any] | None = None
    try:
        with _open(
            argparse.Namespace(path="auto", index=None, software_id=10)
        ) as mouse:
            device_info = {
                "path": mouse.path,
                "index": mouse.device_index,
                "name": mouse.name(),
                "model_id": mouse.model_id(),
                "haptics": True,
            }
        device_ok = True
        device_detail = f"{device_info['name']} at {device_info['path']} index {device_info['index']:#04x}"
    except PermissionDenied as exc:
        device_ok = False
        device_detail = str(exc)
    except (MX4Error, OSError, ValueError) as exc:
        device_ok = False
        device_detail = str(exc)
    checks.append(
        {
            "name": "mx master 4",
            "ok": device_ok,
            "required": True,
            "detail": device_detail,
        }
    )
    if args.json:
        _print_json({"checks": checks, "device": device_info})
    else:
        for check in checks:
            if check["ok"]:
                label = "ok"
            elif check["required"]:
                label = "!!"
            else:
                label = "warn"
            print(f"[{label}] {check['name']:<14} {check['detail']}")
        if device_ok and uinput_ok:
            print("\nAll required checks passed.")
        else:
            print(
                "\nFix the [!!] items above. See docs/gentoo-gnome.md for Gentoo setup."
            )
    return 0 if device_ok and uinput_ok else 1


def cmd_daemon(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    config = load_config(args.config)
    daemon = Daemon(config, dry_run=args.dry_run)
    daemon.run_forever()
    return 0


# -- parser -------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mx4",
        description="Control and build on the Logitech MX Master 4's haptics and gestures over HID++.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    status = subparsers.add_parser(
        "status", help="show battery, haptics, force threshold, and controls"
    )
    _add_device_args(status)
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    features = subparsers.add_parser(
        "features", help="list the device's HID++ feature table"
    )
    _add_device_args(features)
    features.add_argument("--json", action="store_true")
    features.set_defaults(func=cmd_features)

    probe = subparsers.add_parser(
        "probe", help="dump identity, firmware, haptics, force, and control state"
    )
    _add_device_args(probe)
    probe.add_argument("--json", action="store_true")
    probe.set_defaults(func=cmd_probe)

    # haptic ...
    haptic = subparsers.add_parser("haptic", help="read or drive the haptic engine")
    haptic_sub = haptic.add_subparsers(dest="haptic_command", required=True)
    h_status = haptic_sub.add_parser(
        "status", help="show config, capabilities, and engine status"
    )
    _add_device_args(h_status)
    h_status.add_argument("--json", action="store_true")
    h_status.set_defaults(func=cmd_haptic_status)
    h_waves = haptic_sub.add_parser(
        "waveforms", help="list the waveform catalog and device support"
    )
    _add_device_args(h_waves)
    h_waves.add_argument("--json", action="store_true")
    h_waves.set_defaults(func=cmd_haptic_waveforms)
    h_play = haptic_sub.add_parser("play", help="play one waveform by name or number")
    _add_device_args(h_play)
    h_play.add_argument(
        "waveform", help="e.g. happy_alert, damp_state_change, completed, or 0x05"
    )
    h_play.add_argument("--repeat", type=int, default=1)
    h_play.add_argument(
        "--delay", type=float, default=0.35, help="seconds between repeats"
    )
    h_play.add_argument("--json", action="store_true")
    h_play.set_defaults(func=cmd_haptic_play)
    h_demo = haptic_sub.add_parser(
        "demo", help="play every supported waveform in order"
    )
    _add_device_args(h_demo)
    h_demo.add_argument("--delay", type=float, default=0.45)
    h_demo.add_argument("--json", action="store_true")
    h_demo.set_defaults(func=cmd_haptic_demo)
    h_config = haptic_sub.add_parser(
        "config", help="change enabled, power-save, or intensity"
    )
    _add_device_args(h_config)
    enabled_group = h_config.add_mutually_exclusive_group()
    enabled_group.add_argument(
        "--enable", dest="enabled", action="store_true", default=None
    )
    enabled_group.add_argument(
        "--disable", dest="enabled", action="store_false", default=None
    )
    power_group = h_config.add_mutually_exclusive_group()
    power_group.add_argument(
        "--power-save", dest="power_save", action="store_true", default=None
    )
    power_group.add_argument(
        "--no-power-save", dest="power_save", action="store_false", default=None
    )
    h_config.add_argument("--intensity", type=int, default=None, help="0..100")
    h_config.add_argument("--json", action="store_true")
    h_config.set_defaults(func=cmd_haptic_config)
    h_level = haptic_sub.add_parser(
        "level", help="set intensity 0..100 (0 also disables the engine)"
    )
    _add_device_args(h_level)
    h_level.add_argument("value", type=int)
    h_level.add_argument("--json", action="store_true")
    h_level.set_defaults(func=cmd_haptic_level)
    h_on = haptic_sub.add_parser("on", help="enable the haptic engine")
    _add_device_args(h_on)
    h_on.add_argument("--json", action="store_true")
    h_on.set_defaults(func=cmd_haptic_enable, enabled=True)
    h_off = haptic_sub.add_parser("off", help="disable the haptic engine")
    _add_device_args(h_off)
    h_off.add_argument("--json", action="store_true")
    h_off.set_defaults(func=cmd_haptic_enable, enabled=False)

    # force ...
    force = subparsers.add_parser(
        "force", help="inspect or set the Sense Panel press threshold"
    )
    force_sub = force.add_subparsers(dest="force_command", required=True)
    f_show = force_sub.add_parser(
        "show", help="show force button metadata and current threshold"
    )
    _add_device_args(f_show)
    f_show.add_argument("--json", action="store_true")
    f_show.set_defaults(func=cmd_force_show)
    f_set = force_sub.add_parser("set", help="set a threshold in device raw units")
    _add_device_args(f_set)
    f_set.add_argument("value", type=int)
    f_set.add_argument("--button", type=_int_auto, default=0)
    f_set.add_argument("--json", action="store_true")
    f_set.set_defaults(func=cmd_force_set)

    # controls ...
    controls = subparsers.add_parser(
        "controls", help="inspect controls and their reporting state"
    )
    controls_sub = controls.add_subparsers(dest="controls_command", required=True)
    c_list = controls_sub.add_parser("list", help="list the control table")
    _add_device_args(c_list)
    c_list.add_argument("--json", action="store_true")
    c_list.set_defaults(func=cmd_controls_list)
    c_show = controls_sub.add_parser("show", help="show one control by CID")
    _add_device_args(c_show)
    c_show.add_argument("cid", type=_int_auto, help="control ID, e.g. 0x00c3")
    c_show.add_argument("--json", action="store_true")
    c_show.set_defaults(func=cmd_controls_show)

    # watch ...
    watch = subparsers.add_parser(
        "watch", help="temporarily divert buttons and print their gestures"
    )
    _add_device_args(watch)
    watch.add_argument(
        "--cid",
        type=_int_auto,
        action="append",
        help="control ID to watch (repeatable)",
    )
    watch.add_argument(
        "--no-raw-xy", action="store_true", help="do not divert raw XY (tap/hold only)"
    )
    watch.add_argument(
        "--threshold", type=int, default=100, help="swipe threshold in sensor counts"
    )
    watch.add_argument(
        "--hold-ms", type=int, default=450, help="hold threshold in milliseconds"
    )
    watch.add_argument(
        "--duration", type=float, default=None, help="stop after N seconds"
    )
    watch.set_defaults(func=cmd_watch)

    # actions ...
    actions = subparsers.add_parser(
        "actions", help="list built-in actions and key names"
    )
    actions.add_argument("--json", action="store_true")
    actions.set_defaults(func=cmd_actions)

    # config ...
    config = subparsers.add_parser("config", help="manage ~/.config/mx4/config.toml")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    cfg_path = config_sub.add_parser("path", help="print the default config path")
    cfg_path.set_defaults(func=cmd_config_path)
    cfg_init = config_sub.add_parser("init", help="write the default config file")
    cfg_init.add_argument(
        "--path", default=None, help="destination (default: ~/.config/mx4/config.toml)"
    )
    cfg_init.add_argument(
        "--force", action="store_true", help="overwrite an existing file"
    )
    cfg_init.set_defaults(func=cmd_config_init)
    cfg_default = config_sub.add_parser("default", help="print the default config TOML")
    cfg_default.set_defaults(func=cmd_config_default)
    cfg_show = config_sub.add_parser("show", help="show the effective config")
    cfg_show.add_argument("--config", default=None, help="config file to read")
    cfg_show.add_argument("--json", action="store_true")
    cfg_show.set_defaults(func=cmd_config_show)

    # doctor ...
    doctor = subparsers.add_parser(
        "doctor", help="check permissions, uinput, hidraw nodes, and the mouse"
    )
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    # daemon ...
    daemon = subparsers.add_parser("daemon", help="run the gesture + haptic daemon")
    daemon.add_argument(
        "--config",
        default=None,
        help="config file (default: ~/.config/mx4/config.toml)",
    )
    daemon.add_argument(
        "--dry-run", action="store_true", help="log actions instead of injecting them"
    )
    daemon.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="debug logging, including recognized gestures",
    )
    daemon.set_defaults(func=cmd_daemon)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130
    except (MX4Error, OSError, ValueError) as exc:
        print(f"mx4: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
