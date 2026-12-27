"""Exceptions raised by the MX Master 4 SDK."""

from __future__ import annotations

ERROR_NAMES: dict[int, str] = {
    0x00: "NO_ERROR",
    0x01: "UNKNOWN",
    0x02: "INVALID_ARGUMENT",
    0x03: "OUT_OF_RANGE",
    0x04: "HW_ERROR",
    0x05: "LOGITECH_INTERNAL",
    0x06: "INVALID_FEATURE_INDEX",
    0x07: "INVALID_FUNCTION_ID",
    0x08: "BUSY",
    0x09: "UNSUPPORTED",
}


class MX4Error(Exception):
    """Base class for every error raised by this package."""


class TransportError(MX4Error):
    """The hidraw transport could not be opened, read, or written."""


class PermissionDenied(TransportError):
    """The process lacks permission to open a hidraw or uinput node."""


class DeviceNotFound(MX4Error):
    """No matching HID++ 2.0 device answered."""


class DeviceDisconnected(MX4Error):
    """The device disappeared while a request was in flight."""


class ProtocolError(MX4Error):
    """The device sent bytes that do not follow the HID++ 2.0 framing."""


class RequestTimeout(ProtocolError):
    """No matching HID++ reply arrived before the deadline."""


class UnsupportedResponse(ProtocolError):
    """A reply had an unexpected shape or an impossible field value."""


class FeatureNotSupported(ProtocolError):
    """The device does not expose the requested HID++ feature."""

    def __init__(self, feature_id: int) -> None:
        self.feature_id = feature_id
        super().__init__(f"feature 0x{feature_id:04x} is not supported by this device")


class FeatureCallError(ProtocolError):
    """The device returned a HID++ 2.0 feature error."""

    def __init__(
        self, code: int, feature_id: int | None = None, function: int | None = None
    ) -> None:
        self.code = code
        self.feature_id = feature_id
        self.function = function
        name = ERROR_NAMES.get(code, "UNKNOWN_ERROR_CODE")
        where = ""
        if feature_id is not None and function is not None:
            where = f" (feature 0x{feature_id:04x}, function {function})"
        elif feature_id is not None:
            where = f" (feature 0x{feature_id:04x})"
        super().__init__(f"HID++ error 0x{code:02x} {name}{where}")


class ReceiverError(ProtocolError):
    """The receiver returned a HID++ 1.0-style error (for example, slot offline)."""

    def __init__(self, code: int) -> None:
        self.code = code
        super().__init__(f"receiver error 0x{code:02x}")


class ReadOnlyError(MX4Error):
    """The device reports that the requested setting is read-only."""


class VerificationError(MX4Error):
    """A write was acknowledged but reading the value back disagreed."""


class ConfigError(MX4Error):
    """The daemon configuration is invalid."""


class ActionError(MX4Error):
    """An action string could not be parsed or executed."""


class UInputError(MX4Error):
    """The /dev/uinput virtual input device could not be used."""
