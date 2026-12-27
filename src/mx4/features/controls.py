"""Reprogrammable controls feature ``0x1B04`` (SpecialKeysMseButtons v4).

The MX Master 4 exposes its gesture button, thumb-rest Sense Panel, and the
ordinary mouse buttons through this feature. Temporarily diverting a control
turns its presses into HID++ notifications; also enabling raw XY diverts
pointer motion while it is held and reports it as signed dx/dy pairs. That is
the mechanism behind every gesture and the Actions Ring.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, IntFlag

from ..errors import UnsupportedResponse
from ..protocol import Report

FEATURE_ID = 0x1B04
FEATURE_NAME = "ReprogControlsV4"


class ControlId(IntEnum):
    """Control IDs observed on the MX Master 4 (logiops issue #520)."""

    MIDDLE = 0x0052
    BACK = 0x0053
    FORWARD = 0x0056
    GESTURE = 0x00C3
    SMART_SHIFT = 0x00C4
    SENSE_PANEL = 0x01A0


CONTROL_NAMES: dict[int, str] = {
    int(ControlId.MIDDLE): "middle_click",
    int(ControlId.BACK): "back",
    int(ControlId.FORWARD): "forward",
    int(ControlId.GESTURE): "gesture_button",
    int(ControlId.SMART_SHIFT): "smart_shift_button",
    int(ControlId.SENSE_PANEL): "sense_panel",
}


def control_name(cid: int) -> str:
    return CONTROL_NAMES.get(int(cid), f"control_0x{int(cid):04x}")


def _valid_cid(cid: int) -> int:
    try:
        value = int(cid)
    except (TypeError, ValueError):
        raise ValueError(f"control ID must be an integer, got {cid!r}") from None
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"control ID must be within 0..0xFFFF, got {value}")
    return value


class CidFlags(IntFlag):
    MOUSE = 1 << 0
    FUNCTION_KEY = 1 << 1
    HOTKEY = 1 << 2
    FN_TOGGLE = 1 << 3
    REPROGRAMMABLE = 1 << 4
    DIVERTABLE = 1 << 5
    PERSISTENTLY_DIVERTABLE = 1 << 6
    VIRTUAL = 1 << 7
    RAW_XY = 1 << 8
    FORCE_RAW_XY = 1 << 9
    ANALYTICS_KEY_EVENTS = 1 << 10
    RAW_WHEEL = 1 << 11


@dataclass(frozen=True)
class ControlInfo:
    cid: int
    task_id: int
    flags: CidFlags
    position: int
    group: int
    group_mask: int

    @property
    def name(self) -> str:
        return control_name(self.cid)

    @property
    def divertable(self) -> bool:
        return bool(self.flags & CidFlags.DIVERTABLE)

    @property
    def supports_raw_xy(self) -> bool:
        return bool(self.flags & CidFlags.RAW_XY)

    @property
    def supports_force_raw_xy(self) -> bool:
        return bool(self.flags & CidFlags.FORCE_RAW_XY)

    @property
    def supports_raw_wheel(self) -> bool:
        return bool(self.flags & CidFlags.RAW_WHEEL)


@dataclass(frozen=True)
class ControlReporting:
    cid: int
    diverted: bool = False
    persistently_diverted: bool = False
    raw_xy: bool = False
    force_raw_xy: bool = False
    remap: int | None = None
    analytics_key_events: bool = False
    raw_wheel: bool = False

    @classmethod
    def from_payload(cls, payload: bytes) -> ControlReporting:
        if len(payload) < 5:
            raise UnsupportedResponse("CID reporting reply is shorter than five bytes")
        cid = int.from_bytes(payload[0:2], "big")
        flags = payload[2]
        remap_value = int.from_bytes(payload[3:5], "big")
        extra = payload[5] if len(payload) > 5 else 0
        return cls(
            cid=cid,
            diverted=bool(flags & 0x01),
            persistently_diverted=bool(flags & 0x04),
            raw_xy=bool(flags & 0x10),
            force_raw_xy=bool(flags & 0x40),
            remap=remap_value or None,
            analytics_key_events=bool(extra & 0x01),
            raw_wheel=bool(extra & 0x04),
        )


@dataclass(frozen=True)
class ControlReportingChange:
    """Optional fields for ``setCidReporting``; ``None`` means leave unchanged."""

    diverted: bool | None = None
    persistently_diverted: bool | None = None
    raw_xy: bool | None = None
    force_raw_xy: bool | None = None
    remap: int | None = None
    analytics_key_events: bool | None = None
    raw_wheel: bool | None = None

    def to_payload(self, cid: int) -> bytes:
        payload = bytearray(16)
        payload[0:2] = int(cid).to_bytes(2, "big")
        if self.diverted is not None:
            payload[2] |= 0x02 | int(self.diverted)
        if self.persistently_diverted is not None:
            payload[2] |= 0x08 | (int(self.persistently_diverted) << 2)
        if self.raw_xy is not None:
            payload[2] |= 0x20 | (int(self.raw_xy) << 4)
        if self.force_raw_xy is not None:
            payload[2] |= 0x80 | (int(self.force_raw_xy) << 6)
        if self.remap is not None:
            payload[3:5] = int(self.remap).to_bytes(2, "big")
        if self.analytics_key_events is not None:
            payload[5] |= 0x02 | int(self.analytics_key_events)
        if self.raw_wheel is not None:
            payload[5] |= 0x08 | (int(self.raw_wheel) << 2)
        return bytes(payload)


@dataclass(frozen=True)
class ControlReportingEcho:
    cid: int
    diverted: bool | None = None
    persistently_diverted: bool | None = None
    raw_xy: bool | None = None
    force_raw_xy: bool | None = None
    remap: int | None = None
    analytics_key_events: bool | None = None
    raw_wheel: bool | None = None

    @classmethod
    def from_payload(cls, payload: bytes) -> ControlReportingEcho:
        if len(payload) < 6:
            raise UnsupportedResponse("CID reporting echo is shorter than six bytes")
        cid = int.from_bytes(payload[0:2], "big")
        flags = payload[2]
        remap_value = int.from_bytes(payload[3:5], "big")
        extra = payload[5]

        def optional(valid_bit: int, value_bit: int) -> bool | None:
            if flags & (1 << valid_bit):
                return bool(flags & (1 << value_bit))
            return None

        return cls(
            cid=cid,
            diverted=optional(1, 0),
            persistently_diverted=optional(3, 2),
            raw_xy=optional(5, 4),
            force_raw_xy=optional(7, 6),
            remap=remap_value or None,
            analytics_key_events=(bool(extra & 0x01) if extra & 0x02 else None),
            raw_wheel=(bool(extra & 0x04) if extra & 0x08 else None),
        )


# -- unsolicited notifications ------------------------------------------------


@dataclass(frozen=True)
class DivertedButtonsEvent:
    """Function 0 broadcast: the complete set of controls currently pressed."""

    cids: tuple[int, ...]


@dataclass(frozen=True)
class RawMouseMoveEvent:
    """Function 1 broadcast: relative pointer movement while a raw-XY control is held."""

    dx: int
    dy: int


@dataclass(frozen=True)
class AnalyticsKeyEvent:
    cid: int
    event: int


@dataclass(frozen=True)
class AnalyticsKeyEventsEvent:
    """Function 2 broadcast: up to five analytics key event entries."""

    entries: tuple[AnalyticsKeyEvent, ...]


@dataclass(frozen=True)
class RawWheelEvent:
    """Function 4 broadcast: raw wheel motion while a raw-wheel control is held."""

    resolution: int
    periods: int
    delta_vertical: int


ControlsEvent = (
    DivertedButtonsEvent | RawMouseMoveEvent | AnalyticsKeyEventsEvent | RawWheelEvent
)


def _signed_u16(value: int) -> int:
    return value - 0x10000 if value & 0x8000 else value


class ControlsFeature:
    """Typed access to feature ``0x1B04`` and its notification stream."""

    FEATURE_ID = FEATURE_ID

    def __init__(self, device: object) -> None:
        self._device = device

    def _feature_index(self) -> int:
        return self._device.feature_index(FEATURE_ID)  # type: ignore[attr-defined]

    def _call(
        self, function: int, params: bytes = b"", *, long: bool | None = None
    ) -> Report:
        return self._device.call(FEATURE_ID, function, params, long=long)  # type: ignore[attr-defined]

    def count(self) -> int:
        reply = self._call(0)
        return reply.payload[0]

    def info(self, index: int) -> ControlInfo:
        if not 0 <= index <= 0xFF:
            raise ValueError("control table index must be within 0..255")
        reply = self._call(1, bytes([index, 0, 0]))
        if not reply.is_long:
            raise UnsupportedResponse("getCidInfo reply must be a long report")
        payload = reply.payload
        flags = CidFlags(payload[4] | (payload[8] << 8))
        return ControlInfo(
            cid=int.from_bytes(payload[0:2], "big"),
            task_id=int.from_bytes(payload[2:4], "big"),
            flags=flags,
            position=payload[5],
            group=payload[6],
            group_mask=payload[7],
        )

    def list_controls(self) -> list[ControlInfo]:
        controls: list[ControlInfo] = []
        for index in range(self.count()):
            info = self.info(index)
            if info.cid == 0:
                continue
            controls.append(info)
        return controls

    def get_reporting(self, cid: int) -> ControlReporting:
        cid = _valid_cid(cid)
        payload = self._call(2, cid.to_bytes(2, "big") + b"\x00").payload
        reporting = ControlReporting.from_payload(payload)
        if reporting.cid != cid:
            raise UnsupportedResponse(
                f"getCidReporting replied for control 0x{reporting.cid:04x}, "
                f"not the requested 0x{cid:04x}"
            )
        return reporting

    def set_reporting(
        self,
        cid: int,
        change: ControlReportingChange | None = None,
        **kwargs: bool | None,
    ) -> ControlReportingEcho:
        """Apply selected reporting changes and return the device's echo.

        ``set_reporting(cid, diverted=True, raw_xy=True)`` is equivalent to
        passing a :class:`ControlReportingChange`.
        """
        cid = _valid_cid(cid)
        if change is not None and kwargs:
            raise TypeError(
                "pass either a ControlReportingChange or keyword fields, not both"
            )
        if change is None:
            allowed = {
                "diverted",
                "persistently_diverted",
                "raw_xy",
                "force_raw_xy",
                "remap",
                "analytics_key_events",
                "raw_wheel",
            }
            unknown = sorted(set(kwargs) - allowed)
            if unknown:
                raise TypeError(f"unknown reporting fields: {', '.join(unknown)}")
            change = ControlReportingChange(**kwargs)  # type: ignore[arg-type]
        if change.remap is not None and not 0 <= int(change.remap) <= 0xFFFF:
            raise ValueError("remap control ID must be within 0..0xFFFF")
        reply = self._call(3, change.to_payload(cid), long=True)
        echo = ControlReportingEcho.from_payload(reply.payload)
        if echo.cid != cid:
            raise UnsupportedResponse(
                f"setCidReporting echoed control 0x{echo.cid:04x}, "
                f"not the requested 0x{cid:04x}"
            )
        return echo

    def divert(
        self, cid: int, *, enabled: bool = True, raw_xy: bool | None = None
    ) -> ControlReporting:
        """Temporarily divert a control, optionally with raw XY movement.

        Disabling diversion also disables raw XY unless ``raw_xy`` is given
        explicitly. Returns the reporting state read back from the device.
        """
        if enabled:
            change = ControlReportingChange(diverted=True, raw_xy=raw_xy)
        else:
            change = ControlReportingChange(
                diverted=False, raw_xy=False if raw_xy is None else raw_xy
            )
        self.set_reporting(cid, change)
        return self.get_reporting(cid)

    def restore(self, reporting: ControlReporting) -> ControlReporting:
        """Write a previously read :class:`ControlReporting` state back."""
        change = ControlReportingChange(
            diverted=reporting.diverted,
            persistently_diverted=reporting.persistently_diverted,
            raw_xy=reporting.raw_xy,
            force_raw_xy=reporting.force_raw_xy,
            remap=reporting.remap,
            analytics_key_events=reporting.analytics_key_events,
            raw_wheel=reporting.raw_wheel,
        )
        self.set_reporting(reporting.cid, change)
        return self.get_reporting(reporting.cid)

    def capabilities(self) -> dict[str, bool]:
        """Feature-level capabilities (v6 firmware; raises on older versions)."""
        payload = self._call(4).payload
        return {"reset_all_cid_report_settings": bool(payload[0] & 0x01)}

    def reset_all(self) -> None:
        self._call(5)

    def decode_event(
        self,
        report: Report,
        *,
        feature_index: int | None = None,
        device_index: int | None = None,
    ) -> ControlsEvent | None:
        """Decode an unsolicited ``0x1B04`` broadcast, or return None."""
        if report.software_id != 0:
            return None
        if feature_index is None:
            feature_index = self._feature_index()
        if device_index is None:
            device_index = getattr(self._device, "device_index", None)
        if device_index is not None and report.device_index != device_index:
            return None
        if report.feature_index != feature_index:
            return None
        payload = report.payload
        if report.function == 0:
            cids = tuple(
                cid
                for offset in range(0, 8, 2)
                if (cid := int.from_bytes(payload[offset : offset + 2], "big")) != 0
            )
            return DivertedButtonsEvent(cids=cids)
        if report.function == 1:
            return RawMouseMoveEvent(
                dx=_signed_u16(int.from_bytes(payload[0:2], "big")),
                dy=_signed_u16(int.from_bytes(payload[2:4], "big")),
            )
        if report.function == 2:
            entries: list[AnalyticsKeyEvent] = []
            for offset in range(0, 15, 3):
                cid = int.from_bytes(payload[offset : offset + 2], "big")
                if cid:
                    entries.append(
                        AnalyticsKeyEvent(cid=cid, event=payload[offset + 2])
                    )
            return AnalyticsKeyEventsEvent(entries=tuple(entries))
        if report.function == 4:
            return RawWheelEvent(
                resolution=(payload[0] >> 4) & 0x01,
                periods=payload[0] & 0x0F,
                delta_vertical=_signed_u16(int.from_bytes(payload[1:3], "big")),
            )
        return None
