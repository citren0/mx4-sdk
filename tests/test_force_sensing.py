from __future__ import annotations

import pytest
from helpers import FakeFeatureDevice

from mx4.errors import ReadOnlyError, UnsupportedResponse
from mx4.features.force_sensing import FEATURE_ID, ForceSensingFeature

INFO_PAYLOAD = bytes.fromhex("00 01 13 e1 1a 70 0f e7")


def queue_info(device, *, flags: bytes = b"\x00\x01", current: int = 5089):
    device.queue(FEATURE_ID, 1, flags + bytes.fromhex("13 e1 1a 70 0f e7"), long=True)
    device.queue(FEATURE_ID, 2, current.to_bytes(2, "big"))


def test_count_reads_function_zero():
    device = FakeFeatureDevice()
    device.queue(FEATURE_ID, 0, b"\x01")
    assert ForceSensingFeature(device).count() == 1


def test_info_parses_flags_default_max_min_and_current():
    device = FakeFeatureDevice()
    queue_info(device)
    info = ForceSensingFeature(device).info(0)
    assert info.index == 0
    assert info.capabilities == 0x0001
    assert info.changeable
    assert info.default == 5089
    assert info.maximum == 6768
    assert info.minimum == 4071
    assert info.current == 5089
    assert device.calls[0] == (FEATURE_ID, 1, b"\x00\x00\x00", None)
    assert device.calls[1] == (FEATURE_ID, 2, b"\x00\x00\x00", None)


def test_info_preserves_unknown_flag_bits_but_only_bit_zero_grants_writes():
    device = FakeFeatureDevice()
    device.queue(FEATURE_ID, 1, bytes.fromhex("80 01 13 e1 1a 70 0f e7"), long=True)
    device.queue(FEATURE_ID, 2, (5089).to_bytes(2, "big"))
    info = ForceSensingFeature(device).info(0)
    assert info.capabilities == 0x8001
    assert info.changeable


def test_metadata_requires_a_long_reply():
    device = FakeFeatureDevice()
    device.queue(FEATURE_ID, 1, b"\x00\x01\x13", long=False)
    with pytest.raises(UnsupportedResponse):
        ForceSensingFeature(device).info(0)


@pytest.mark.parametrize(
    "fields",
    [
        "00 01 0f e7 1a 70 0f e8",  # max below min
        "00 01 0f e6 1a 70 0f e7",  # default below min
        "00 01 1a 71 1a 70 0f e7",  # default above max
    ],
)
def test_metadata_rejects_impossible_ranges_without_reading_current(fields):
    device = FakeFeatureDevice()
    device.queue(FEATURE_ID, 1, bytes.fromhex(fields), long=True)
    with pytest.raises(UnsupportedResponse):
        ForceSensingFeature(device).info(0)
    assert len(device.calls) == 1


def test_set_threshold_writes_big_endian_and_returns_readback():
    device = FakeFeatureDevice()
    queue_info(device, current=5089)  # metadata + current
    device.queue(FEATURE_ID, 3, bytes([0, 0, 0]))  # ack
    device.queue(FEATURE_ID, 2, (5200).to_bytes(2, "big"))  # verified readback
    force = ForceSensingFeature(device)
    actual = force.set_threshold(5200, 0)
    assert actual == 5200
    assert device.calls[-2] == (FEATURE_ID, 3, b"\x00\x14\x50", None)
    assert [call[1] for call in device.calls] == [1, 2, 3, 2]


def test_set_threshold_rejects_read_only_button_without_writing():
    device = FakeFeatureDevice()
    queue_info(device, flags=b"\x00\x00")
    with pytest.raises(ReadOnlyError):
        ForceSensingFeature(device).set_threshold(5089, 0)
    assert [call[1] for call in device.calls] == [1, 2]


@pytest.mark.parametrize("value", [0, 4070, 6769, 0x10000])
def test_set_threshold_rejects_out_of_range_values_without_writing(value):
    device = FakeFeatureDevice()
    queue_info(device, current=5089)
    with pytest.raises(ValueError):
        ForceSensingFeature(device).set_threshold(value, 0)
    assert [call[1] for call in device.calls] == [1, 2]


def test_nonzero_button_index_is_sent_in_metadata_get_and_set():
    device = FakeFeatureDevice()
    device.queue(FEATURE_ID, 1, INFO_PAYLOAD, long=True)
    device.queue(FEATURE_ID, 2, (5000).to_bytes(2, "big"))
    device.queue(FEATURE_ID, 3, bytes([0, 0, 0]))
    device.queue(FEATURE_ID, 2, (5100).to_bytes(2, "big"))
    actual = ForceSensingFeature(device).set_threshold(5100, 1)
    assert actual == 5100
    assert device.calls[0][2] == b"\x01\x00\x00"
    assert device.calls[1][2] == b"\x01\x00\x00"
    assert device.calls[2][2] == b"\x01\x13\xec"
