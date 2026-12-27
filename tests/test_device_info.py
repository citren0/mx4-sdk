from __future__ import annotations

import pytest
from helpers import FakeFeatureDevice

from mx4.errors import UnsupportedResponse
from mx4.features.device_info import (
    DeviceInformationFeature,
    DeviceNameFeature,
    UnifiedBatteryFeature,
)


def test_device_information_parses_unit_id_model_ids_transport_and_capabilities():
    device = FakeFeatureDevice()
    payload = bytes.fromhex("02 11 22 33 44 00 06 b0 42 c5 48 00 00 01 01").ljust(
        16, b"\x00"
    )
    device.queue(0x0003, 0, payload, long=True)
    info = DeviceInformationFeature(device).info()
    assert info.entity_count == 2
    assert info.unit_id == bytes.fromhex("11 22 33 44")
    assert info.unit_id_hex == "11223344"
    assert info.transport == 0x06
    assert info.model_ids == (0xB042, 0xC548, 0x0000)
    assert info.primary_model_id == 0xB042
    assert info.extended_model_id == 1
    assert info.capabilities == 1


def test_firmware_info_decodes_bcd_version_build_prefix_and_transport_pid():
    device = FakeFeatureDevice()
    payload = bytes.fromhex("00 52 42 4d 27 03 00 19 01 b0 42 00 01 02 03 04")
    device.queue(0x0003, 1, payload, long=True)
    firmware = DeviceInformationFeature(device).firmware(0)
    assert firmware.entity_type == 0
    assert firmware.firmware_prefix == "RBM"
    assert (firmware.firmware_number, firmware.revision, firmware.build) == (27, 3, 19)
    assert firmware.version_string == "RBM 27.03.B0019"
    assert firmware.active is True
    assert firmware.transport_pid == 0xB042
    assert firmware.transport_specific_info == bytes.fromhex("b0 42 00 01 02 03 04")


def test_firmware_info_accepts_non_bcd_binary_fields():
    device = FakeFeatureDevice()
    payload = bytes.fromhex("00 52 42 4d 01 0a 00 a9 01 00 00 00 00 00 00 00")
    device.queue(0x0003, 1, payload, long=True)
    firmware = DeviceInformationFeature(device).firmware(0)
    assert (firmware.firmware_number, firmware.revision, firmware.build) == (2, 66, 169)
    assert firmware.transport_pid == 0


def test_firmware_info_requires_long_reply():
    device = FakeFeatureDevice()
    device.queue(0x0003, 1, b"\x00\x52\x42", long=False)
    with pytest.raises(UnsupportedResponse):
        DeviceInformationFeature(device).firmware(0)


def test_device_name_reads_one_long_chunk_and_trims_to_declared_length():
    device = FakeFeatureDevice()
    name = b"MX Master 4"
    device.queue(0x0005, 0, bytes([len(name)]))
    device.queue(0x0005, 1, name.ljust(16, b"\x00"), long=True)
    assert DeviceNameFeature(device).name() == "MX Master 4"
    assert device.calls[0][1] == 0
    assert device.calls[1][2] == b"\x00\x00\x00"


def test_device_name_concatenates_multiple_short_chunks():
    device = FakeFeatureDevice()
    device.queue(0x0005, 0, b"\x05")
    device.queue(0x0005, 1, b"MX ")
    device.queue(0x0005, 1, b"Ma\x00")
    assert DeviceNameFeature(device).name() == "MX Ma"
    assert device.calls[1][2] == b"\x00\x00\x00"
    assert device.calls[2][2] == b"\x03\x00\x00"


def test_device_name_empty_and_device_type():
    device = FakeFeatureDevice()
    device.queue(0x0005, 0, b"\x00")
    assert DeviceNameFeature(device).name() == ""
    device.queue(0x0005, 2, b"\x03")
    assert DeviceNameFeature(device).device_type() == "mouse"
    device.queue(0x0005, 2, b"\x63")
    assert DeviceNameFeature(device).device_type() == "type_99"


def test_battery_status_and_names():
    device = FakeFeatureDevice()
    device.queue(0x1004, 1, bytes([85, 4, 0, 0x02, 0x00, 0x00]), long=True)
    status = UnifiedBatteryFeature(device).status()
    assert status.percent == 85
    assert status.level == 4 and status.level_name == "good"
    assert status.charging == 0 and status.charging_name == "discharging"
    assert not status.is_charging
    assert status.raw[0:3] == bytes([85, 4, 0])

    device.queue(0x1004, 1, bytes([42, 2, 1]))
    status = UnifiedBatteryFeature(device).status()
    assert status.level_name == "low"
    assert status.charging_name == "charging"
    assert status.is_charging


@pytest.mark.parametrize(
    ("raw", "level", "charging", "level_name", "charging_name", "is_charging"),
    [
        (bytes([1, 1, 2]), 1, 2, "critical", "charging_nearly_full", True),
        (bytes([2, 8, 3]), 8, 3, "full", "full", False),
        (bytes([3, 0, 4]), 0, 4, "level_0", "charging_slow", True),
        (bytes([4, 16, 5]), 16, 5, "level_16", "invalid_battery", False),
        (bytes([5, 2, 6]), 2, 6, "low", "thermal_error", False),
        (bytes([6, 2, 7]), 2, 7, "low", "charging_error", False),
        (bytes([7, 2, 99]), 2, 99, "low", "status_99", False),
    ],
)
def test_battery_level_and_charging_names(
    raw, level, charging, level_name, charging_name, is_charging
):
    device = FakeFeatureDevice()
    device.queue(0x1004, 1, raw)
    status = UnifiedBatteryFeature(device).status()
    assert (status.percent, status.level, status.charging) == (raw[0], level, charging)
    assert (status.level_name, status.charging_name, status.is_charging) == (
        level_name,
        charging_name,
        is_charging,
    )


def test_battery_rejects_out_of_range_percentage():
    device = FakeFeatureDevice()
    device.queue(0x1004, 1, bytes([101, 4, 0]))
    with pytest.raises(UnsupportedResponse):
        UnifiedBatteryFeature(device).status()
