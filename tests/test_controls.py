from __future__ import annotations

import pytest
from helpers import FakeFeatureDevice, report

from mx4.errors import UnsupportedResponse
from mx4.features.controls import (
    AnalyticsKeyEventsEvent,
    CidFlags,
    ControlId,
    ControlReporting,
    ControlReportingChange,
    ControlsFeature,
    DivertedButtonsEvent,
    RawMouseMoveEvent,
    RawWheelEvent,
    control_name,
)


def make_feature():
    device = FakeFeatureDevice()
    return device, ControlsFeature(device)


def long_payload(hex_bytes: str) -> bytes:
    raw = bytes.fromhex(hex_bytes)
    assert len(raw) <= 16
    return raw.ljust(16, b"\x00")


def test_control_id_names_for_mx_master_4():
    assert ControlId.MIDDLE == 0x0052
    assert ControlId.BACK == 0x0053
    assert ControlId.FORWARD == 0x0056
    assert ControlId.GESTURE == 0x00C3
    assert ControlId.SMART_SHIFT == 0x00C4
    assert ControlId.SENSE_PANEL == 0x01A0
    assert control_name(0x01A0) == "sense_panel"
    assert control_name(0x9999) == "control_0x9999"


def test_count_and_info_parse_flags_and_position():
    device, controls = make_feature()
    device.queue(0x1B04, 0, b"\x07")
    assert controls.count() == 7
    payload = long_payload("01 a0 01 09 31 05 03 01 01 00")
    device.queue(0x1B04, 1, payload, long=True)
    info = controls.info(3)
    assert info.cid == 0x01A0
    assert info.task_id == 0x0109
    assert info.flags == CidFlags(0x0131)
    assert info.divertable
    assert info.supports_raw_xy
    assert not info.supports_force_raw_xy
    assert info.position == 5
    assert info.group == 3
    assert info.group_mask == 1
    assert device.calls[-1] == (0x1B04, 1, b"\x03\x00\x00", None)


def test_info_requires_long_reply():
    device, controls = make_feature()
    device.queue(0x1B04, 1, b"\x01\xa0\x01", long=False)
    with pytest.raises(UnsupportedResponse):
        controls.info(0)


def test_list_controls_skips_zero_rows():
    device, controls = make_feature()
    device.queue(0x1B04, 0, b"\x03")
    device.queue(0x1B04, 1, long_payload("00 c3 01 00 31 00 02 00 01"), long=True)
    device.queue(0x1B04, 1, long_payload("00 00 00 00 00 00 00 00 00"), long=True)
    device.queue(0x1B04, 1, long_payload("01 a0 01 09 31 05 03 01 01"), long=True)
    listed = controls.list_controls()
    assert [item.cid for item in listed] == [0x00C3, 0x01A0]


def test_get_reporting_parses_flags_remap_and_extra_byte():
    device, controls = make_feature()
    device.queue(0x1B04, 2, long_payload("00 c3 11 00 00 00"), long=True)
    reporting = controls.get_reporting(0x00C3)
    assert reporting.cid == 0x00C3
    assert reporting.diverted and reporting.raw_xy
    assert not reporting.persistently_diverted
    assert not reporting.force_raw_xy
    assert reporting.remap is None
    assert not reporting.analytics_key_events and not reporting.raw_wheel

    device.queue(0x1B04, 2, long_payload("00 c3 44 00 52 05"), long=True)
    reporting = controls.get_reporting(0x00C3)
    assert reporting.persistently_diverted and reporting.force_raw_xy
    assert reporting.remap == 0x0052
    assert reporting.analytics_key_events and reporting.raw_wheel
    assert not reporting.diverted and not reporting.raw_xy


def test_get_reporting_rejects_a_reply_for_another_control():
    device, controls = make_feature()
    device.queue(0x1B04, 2, long_payload("00 52 00 00 00 00"), long=True)
    with pytest.raises(UnsupportedResponse):
        controls.get_reporting(0x00C3)


def test_reporting_change_payload_sets_valid_and_value_bits():
    payload = ControlReportingChange(diverted=True, raw_xy=True).to_payload(0x00C3)
    assert payload[:5] == bytes.fromhex("00 c3 33 00 00")
    assert payload[5:] == bytes(11)

    payload = ControlReportingChange(
        diverted=True,
        persistently_diverted=True,
        raw_xy=True,
        force_raw_xy=True,
        remap=0x0052,
        analytics_key_events=True,
        raw_wheel=True,
    ).to_payload(0x00C3)
    assert payload[:6] == bytes.fromhex("00 c3 ff 00 52 0f")
    assert payload[6:] == bytes(10)

    # Explicit false values set only the valid bit and clear the value bit.
    payload = ControlReportingChange(diverted=False, raw_xy=False).to_payload(0x00C3)
    assert payload[2] == 0x22


def test_set_reporting_echo_is_decoded_and_kwargs_are_supported():
    device, controls = make_feature()
    echo_payload = long_payload("00 c3 33 00 00 00")
    device.queue(0x1B04, 3, echo_payload, long=True)
    echo = controls.set_reporting(0x00C3, diverted=True, raw_xy=True)
    assert echo.cid == 0x00C3
    assert echo.diverted is True
    assert echo.raw_xy is True
    assert echo.persistently_diverted is None
    assert echo.remap is None
    assert device.calls[-1] == (
        0x1B04,
        3,
        ControlReportingChange(diverted=True, raw_xy=True).to_payload(0x00C3),
        True,
    )


def test_set_reporting_echo_reports_unchanged_fields_as_none():
    echo = __import__(
        "mx4.features.controls", fromlist=["ControlReportingEcho"]
    ).ControlReportingEcho.from_payload(
        bytes.fromhex(
            "00 c3 08 00 00 00"
        )  # persistent valid + false, nothing else changed
    )
    assert echo.persistently_diverted is False
    assert echo.diverted is None and echo.raw_xy is None
    assert echo.analytics_key_events is None and echo.raw_wheel is None


def test_set_reporting_rejects_mixed_inputs_and_wrong_cid_echo():
    device, controls = make_feature()
    with pytest.raises(TypeError):
        controls.set_reporting(
            0x00C3, ControlReportingChange(diverted=True), diverted=True
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        controls.set_reporting(0x00C3, not_a_field=True)  # type: ignore[call-arg]
    device.queue(0x1B04, 3, long_payload("00 52 03 00 00 00"), long=True)
    with pytest.raises(UnsupportedResponse):
        controls.set_reporting(0x00C3, diverted=True)


def test_divert_enable_raw_xy_and_readback():
    device, controls = make_feature()
    device.queue(0x1B04, 3, long_payload("00 c3 33 00 00 00"), long=True)
    device.queue(0x1B04, 2, long_payload("00 c3 33 00 00 00"), long=True)
    reporting = controls.divert(0x00C3, enabled=True, raw_xy=True)
    assert reporting.diverted and reporting.raw_xy
    assert [call[1] for call in device.calls] == [3, 2]
    assert device.calls[0][2][:3] == bytes.fromhex("00 c3 33")


def test_divert_without_raw_xy_leaves_it_unchanged_on_enable_but_clears_on_disable():
    device, controls = make_feature()
    device.queue(0x1B04, 3, long_payload("00 c3 03 00 00 00"), long=True)
    device.queue(0x1B04, 2, long_payload("00 c3 03 00 00 00"), long=True)
    controls.divert(0x00C3, enabled=True)
    assert device.calls[0][2][:3] == bytes.fromhex(
        "00 c3 03"
    )  # raw XY unknown -> left alone

    device.queue(0x1B04, 3, long_payload("00 c3 22 00 00 00"), long=True)
    device.queue(0x1B04, 2, long_payload("00 c3 22 00 00 00"), long=True)
    controls.divert(0x00C3, enabled=False)
    assert device.calls[2][2][:3] == bytes.fromhex("00 c3 22")


def test_divert_explicit_raw_xy_false_sets_the_clear_bit():
    device, controls = make_feature()
    device.queue(0x1B04, 3, long_payload("00 c3 23 00 00 00"), long=True)
    device.queue(0x1B04, 2, long_payload("00 c3 23 00 00 00"), long=True)
    controls.divert(0x00C3, enabled=True, raw_xy=False)
    assert device.calls[0][2][:3] == bytes.fromhex("00 c3 23")


def test_restore_writes_every_reported_field_back():
    device, controls = make_feature()
    original = ControlReporting(
        cid=0x00C3,
        diverted=True,
        persistently_diverted=False,
        raw_xy=True,
        force_raw_xy=False,
        remap=0x0052,
        analytics_key_events=True,
        raw_wheel=False,
    )
    device.queue(0x1B04, 3, long_payload("00 c3 bb 00 52 0b"), long=True)
    device.queue(0x1B04, 2, long_payload("00 c3 bb 00 52 0b"), long=True)
    restored = controls.restore(original)
    payload = device.calls[0][2]
    assert payload[:6] == bytes.fromhex("00 c3 bb 00 52 0b")
    assert restored.cid == 0x00C3 and restored.remap == 0x0052
    assert restored.diverted and restored.raw_xy and restored.analytics_key_events
    assert not restored.persistently_diverted and not restored.force_raw_xy
    assert not restored.raw_wheel


def test_feature_capabilities_and_reset_all():
    device, controls = make_feature()
    device.queue(0x1B04, 4, b"\x01")
    assert controls.capabilities() == {"reset_all_cid_report_settings": True}
    device.queue(0x1B04, 5, b"")
    controls.reset_all()
    assert device.calls[-1][1] == 5


def test_decode_diverted_buttons_event_skips_zero_slots():
    _, controls = make_feature()
    event = report(
        0,
        long_payload("00 c3 01 a0 00 00 00 00"),
        feature_index=0x0D,
        software_id=0,
        long=True,
    )
    decoded = controls.decode_event(event)
    assert isinstance(decoded, DivertedButtonsEvent)
    assert decoded.cids == (0x00C3, 0x01A0)

    release = report(0, b"", feature_index=0x0D, software_id=0, long=True)
    decoded = controls.decode_event(release)
    assert isinstance(decoded, DivertedButtonsEvent)
    assert decoded.cids == ()


def test_decode_raw_mouse_move_event_is_signed_big_endian():
    _, controls = make_feature()
    event = report(
        1, bytes.fromhex("ff fb 00 7b"), feature_index=0x0D, software_id=0, long=True
    )
    decoded = controls.decode_event(event)
    assert isinstance(decoded, RawMouseMoveEvent)
    assert (decoded.dx, decoded.dy) == (-5, 123)

    event = report(
        1, bytes.fromhex("80 00 7f ff"), feature_index=0x0D, software_id=0, long=True
    )
    decoded = controls.decode_event(event)
    assert isinstance(decoded, RawMouseMoveEvent)
    assert (decoded.dx, decoded.dy) == (-32768, 32767)


def test_decode_analytics_key_events_batches_five_entries():
    _, controls = make_feature()
    entries = (
        (0x00C3).to_bytes(2, "big")
        + b"\x07"
        + b"\x00\x00\x00"
        + (0x01A0).to_bytes(2, "big")
        + b"\x01"
        + b"\x00" * 6
    )
    event = report(2, entries, feature_index=0x0D, software_id=0, long=True)
    decoded = controls.decode_event(event)
    assert isinstance(decoded, AnalyticsKeyEventsEvent)
    assert [(entry.cid, entry.event) for entry in decoded.entries] == [
        (0x00C3, 7),
        (0x01A0, 1),
    ]


def test_decode_raw_wheel_event_uses_header_nibbles_and_signed_delta():
    _, controls = make_feature()
    event = report(
        4, bytes.fromhex("13 ff fe"), feature_index=0x0D, software_id=0, long=True
    )
    decoded = controls.decode_event(event)
    assert isinstance(decoded, RawWheelEvent)
    assert (decoded.resolution, decoded.periods, decoded.delta_vertical) == (1, 3, -2)


def test_decode_ignores_foreign_replies_other_features_devices_and_unknown_functions():
    _, controls = make_feature()
    assert (
        controls.decode_event(
            report(0, feature_index=0x0D, software_id=0x0A, long=True)
        )
        is None
    )
    assert (
        controls.decode_event(report(0, feature_index=0x0E, software_id=0, long=True))
        is None
    )
    assert (
        controls.decode_event(
            report(0, feature_index=0x0D, device_index=0x02, software_id=0, long=True)
        )
        is None
    )
    assert (
        controls.decode_event(report(3, feature_index=0x0D, software_id=0, long=True))
        is None
    )
    assert (
        controls.decode_event(
            report(0, feature_index=0x0D, software_id=0, long=True), device_index=0x01
        )
        is not None
    )
