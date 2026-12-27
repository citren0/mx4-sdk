"""Identity, name, and battery features used by the CLI and daemon."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import UnsupportedResponse

DEVICE_INFORMATION_ID = 0x0003
DEVICE_NAME_ID = 0x0005
UNIFIED_BATTERY_ID = 0x1004


# -- 0x0003 Device Information ------------------------------------------------


@dataclass(frozen=True)
class DeviceInfo:
    entity_count: int
    unit_id: bytes
    transport: int
    model_ids: tuple[int, int, int]
    extended_model_id: int
    capabilities: int

    @property
    def unit_id_hex(self) -> str:
        return self.unit_id.hex()

    @property
    def primary_model_id(self) -> int:
        for model_id in self.model_ids:
            if model_id:
                return model_id
        return 0


@dataclass(frozen=True)
class FirmwareInfo:
    entity_index: int
    entity_type: int
    firmware_prefix: str
    firmware_number: int
    revision: int
    build: int
    active: bool
    transport_pid: int | None
    transport_specific_info: bytes

    @property
    def version_string(self) -> str:
        return f"{self.firmware_prefix} {self.firmware_number:02d}.{self.revision:02d}.B{self.build:04d}"


def _packed_bcd_u8(bcd: int) -> int | None:
    high, low = bcd >> 4, bcd & 0x0F
    if high <= 9 and low <= 9:
        return high * 10 + low
    return None


def _four_digit_field(raw: int) -> int:
    high = _packed_bcd_u8((raw >> 8) & 0xFF)
    low = _packed_bcd_u8(raw & 0xFF)
    if high is not None and low is not None:
        return high * 100 + low
    return min(raw, 9999)


class DeviceInformationFeature:
    FEATURE_ID = DEVICE_INFORMATION_ID

    def __init__(self, device: object) -> None:
        self._device = device

    def info(self) -> DeviceInfo:
        payload = self._device.call(DEVICE_INFORMATION_ID, 0).payload  # type: ignore[attr-defined]
        if len(payload) < 15:
            raise UnsupportedResponse("device information reply is too short")
        return DeviceInfo(
            entity_count=payload[0],
            unit_id=bytes(payload[1:5]),
            transport=payload[6],
            model_ids=(
                int.from_bytes(payload[7:9], "big"),
                int.from_bytes(payload[9:11], "big"),
                int.from_bytes(payload[11:13], "big"),
            ),
            extended_model_id=payload[13],
            capabilities=payload[14],
        )

    def firmware(self, entity_index: int = 0) -> FirmwareInfo:
        reply = self._device.call(DEVICE_INFORMATION_ID, 1, bytes([entity_index, 0, 0]))  # type: ignore[attr-defined]
        if not reply.is_long:
            raise UnsupportedResponse("firmware info reply must be a long report")
        payload = reply.payload
        try:
            prefix = payload[1:4].decode("ascii").rstrip("\x00")
        except UnicodeDecodeError:
            prefix = payload[1:4].decode("ascii", errors="replace").rstrip("\x00")
        version = _four_digit_field(int.from_bytes(payload[4:6], "big"))
        entity_type = payload[0]
        active = bool(payload[8] & 0x01)
        transport = bytes(payload[9:16])
        return FirmwareInfo(
            entity_index=entity_index,
            entity_type=entity_type,
            firmware_prefix=prefix,
            firmware_number=version // 100,
            revision=version % 100,
            build=_four_digit_field(int.from_bytes(payload[6:8], "big")),
            active=active,
            transport_pid=int.from_bytes(transport[0:2], "big")
            if active and entity_type == 0
            else None,
            transport_specific_info=transport,
        )


# -- 0x0005 Device Type and Name ---------------------------------------------

_DEVICE_TYPES = {
    0: "keyboard",
    1: "remote_control",
    2: "numpad",
    3: "mouse",
    4: "trackpad",
    5: "trackball",
    6: "presenter",
    7: "receiver",
    8: "headset",
    9: "webcam",
    10: "steering_wheel",
    11: "joystick",
    12: "gamepad",
    13: "dock",
    14: "speaker",
    15: "microphone",
    16: "illumination_light",
    17: "programmable_controller",
    18: "car_sim_pedals",
    19: "adapter",
}


class DeviceNameFeature:
    FEATURE_ID = DEVICE_NAME_ID

    def __init__(self, device: object) -> None:
        self._device = device

    def length(self) -> int:
        return self._device.call(DEVICE_NAME_ID, 0).payload[0]  # type: ignore[attr-defined]

    def name(self) -> str:
        length = self.length()
        if length == 0:
            return ""
        name = bytearray()
        while len(name) < length:
            reply = self._device.call(DEVICE_NAME_ID, 1, bytes([len(name), 0, 0]))  # type: ignore[attr-defined]
            chunk_size = 16 if reply.is_long else 3
            take = min(chunk_size, length - len(name))
            chunk = reply.payload[:take]
            if not chunk:
                break
            name.extend(chunk)
        return bytes(name).decode("utf-8", errors="replace").rstrip("\x00")

    def device_type(self) -> str:
        value = self._device.call(DEVICE_NAME_ID, 2).payload[0]  # type: ignore[attr-defined]
        return _DEVICE_TYPES.get(value, f"type_{value}")


# -- 0x1004 Unified Battery ---------------------------------------------------


@dataclass(frozen=True)
class BatteryStatus:
    percent: int
    level: int
    charging: int
    raw: bytes

    @property
    def level_name(self) -> str:
        return {1: "critical", 2: "low", 4: "good", 8: "full"}.get(
            self.level, f"level_{self.level}"
        )

    @property
    def charging_name(self) -> str:
        return {
            0: "discharging",
            1: "charging",
            2: "charging_nearly_full",
            3: "full",
            4: "charging_slow",
            5: "invalid_battery",
            6: "thermal_error",
            7: "charging_error",
        }.get(self.charging, f"status_{self.charging}")

    @property
    def is_charging(self) -> bool:
        return self.charging in (1, 2, 4)


class UnifiedBatteryFeature:
    FEATURE_ID = UNIFIED_BATTERY_ID

    def __init__(self, device: object) -> None:
        self._device = device

    def status(self) -> BatteryStatus:
        reply = self._device.call(UNIFIED_BATTERY_ID, 1)  # type: ignore[attr-defined]
        payload = reply.payload
        if len(payload) < 3:
            raise UnsupportedResponse(
                "battery status reply is shorter than three bytes"
            )
        if payload[0] > 100:
            raise UnsupportedResponse(
                f"battery percentage {payload[0]} is outside 0..100"
            )
        return BatteryStatus(
            percent=payload[0],
            level=payload[1],
            charging=payload[2],
            raw=bytes(payload),
        )
