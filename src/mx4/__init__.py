"""Unofficial Python SDK for Logitech MX Master 4 haptics and gestures.

The package speaks HID++ 2.0 directly to the mouse over Linux hidraw, with no
Logi Options+ installation and no third-party runtime dependencies.
"""

from __future__ import annotations

from .actions import Action, ActionRunner, VirtualKeyboard, parse_action
from .config import Config, load_config
from .device import HIDPPDevice, open_device
from .errors import (
    ActionError,
    ConfigError,
    DeviceDisconnected,
    DeviceNotFound,
    FeatureCallError,
    FeatureNotSupported,
    MX4Error,
    PermissionDenied,
    ProtocolError,
    ReadOnlyError,
    ReceiverError,
    RequestTimeout,
    TransportError,
    UInputError,
    UnsupportedResponse,
)
from .features.controls import (
    CidFlags,
    ControlId,
    ControlInfo,
    ControlReporting,
    ControlsFeature,
    DivertedButtonsEvent,
    RawMouseMoveEvent,
    RawWheelEvent,
    control_name,
)
from .features.device_info import BatteryStatus
from .features.force_sensing import ForceButtonInfo, ForceSensingFeature
from .features.haptics import (
    WAVEFORMS,
    HapticCapabilities,
    HapticConfig,
    HapticsFeature,
    HapticStatus,
    Waveform,
    parse_waveform,
    waveform_name,
)
from .gestures import (
    GestureDirectionChange,
    GestureEnd,
    GestureRecognizer,
    GestureStart,
    RadialSelector,
    ring_slot,
)
from .mouse import MX4

__version__ = "0.1.0"

__all__ = [
    "MX4",
    "WAVEFORMS",
    "Action",
    "ActionError",
    "ActionRunner",
    "BatteryStatus",
    "CidFlags",
    "Config",
    "ConfigError",
    "ControlId",
    "ControlInfo",
    "ControlReporting",
    "ControlsFeature",
    "DeviceDisconnected",
    "DeviceNotFound",
    "DivertedButtonsEvent",
    "FeatureCallError",
    "FeatureNotSupported",
    "ForceButtonInfo",
    "ForceSensingFeature",
    "GestureDirectionChange",
    "GestureEnd",
    "GestureRecognizer",
    "GestureStart",
    "HIDPPDevice",
    "HapticCapabilities",
    "HapticConfig",
    "HapticStatus",
    "HapticsFeature",
    "MX4Error",
    "PermissionDenied",
    "ProtocolError",
    "RadialSelector",
    "RawMouseMoveEvent",
    "RawWheelEvent",
    "ReadOnlyError",
    "ReceiverError",
    "RequestTimeout",
    "TransportError",
    "UInputError",
    "UnsupportedResponse",
    "VirtualKeyboard",
    "Waveform",
    "control_name",
    "load_config",
    "open_device",
    "parse_action",
    "parse_waveform",
    "ring_slot",
    "waveform_name",
]
