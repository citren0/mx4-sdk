from __future__ import annotations

import pytest

from mx4.errors import PermissionDenied, TransportError
from mx4.transport import (
    HidrawTransport,
    MockTransport,
    descriptor_has_hidpp_long_report,
    list_hidpp_nodes,
    parse_hid_id,
    parse_uevent,
)


def test_parse_uevent_and_hid_id():
    values = parse_uevent(
        "DRIVER=hid-generic\nHID_ID=0003:0000046D:0000B042\nHID_NAME=Logitech USB Receiver\n"
    )
    assert values["DRIVER"] == "hid-generic"
    assert parse_hid_id(values["HID_ID"]) == (0x0003, 0x046D, 0xB042)
    with pytest.raises(ValueError):
        parse_hid_id("bad")


def test_descriptor_detection_looks_for_report_id_0x11():
    assert descriptor_has_hidpp_long_report(b"\x06\x00\xff\x09\x01\x85\x11")
    assert not descriptor_has_hidpp_long_report(b"\x05\x01\x09\x02")


def _make_node(
    root,
    name,
    *,
    vid="0000046D",
    pid="0000B042",
    hid_name="Logitech Bolt Receiver",
    descriptor=b"\x85\x11",
):
    device = root / name / "device"
    device.mkdir(parents=True)
    (device / "uevent").write_text(
        f"HID_ID=0003:{vid}:{pid}\nHID_NAME={hid_name}\nHID_UNIQ=\n"
    )
    (device / "report_descriptor").write_bytes(descriptor)


def test_list_hidpp_nodes_filters_by_vendor_and_long_report_descriptor(tmp_path):
    _make_node(tmp_path, "hidraw4")
    _make_node(tmp_path, "hidraw5", vid="00001234")
    _make_node(tmp_path, "hidraw6", descriptor=b"\x85\x10")
    (tmp_path / "hidraw7").mkdir()  # no device/report_descriptor
    nodes = list_hidpp_nodes(tmp_path)
    assert [node.path for node in nodes] == ["/dev/hidraw4"]
    assert nodes[0].name == "Logitech Bolt Receiver"
    assert nodes[0].product_id == 0xB042
    assert nodes[0].is_mx_master_4_name is False
    assert nodes[0].supports_short is False


def test_list_hidpp_nodes_detects_short_report_support(tmp_path):
    _make_node(tmp_path, "hidraw2", descriptor=b"\x85\x10\x85\x11")
    nodes = list_hidpp_nodes(tmp_path)
    assert nodes[0].supports_short is True


def test_list_hidpp_nodes_marks_mx_master_4_name(tmp_path):
    _make_node(tmp_path, "hidraw2", hid_name="Logitech MX Master 4")
    nodes = list_hidpp_nodes(tmp_path)
    assert nodes[0].is_mx_master_4_name


def test_missing_path_and_missing_dev_are_transport_errors(tmp_path):
    with pytest.raises(TransportError):
        HidrawTransport(tmp_path / "does-not-exist")


def test_permission_denied_carries_actionable_hint(monkeypatch):
    def deny(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("mx4.transport.os.open", deny)
    with pytest.raises(PermissionDenied) as info:
        HidrawTransport("/dev/hidraw4")
    assert "udev rule" in str(info.value)


def test_mock_transport_callbacks_and_injection():
    transport = MockTransport(
        lambda report: report[::-1] if report[0] == 0x10 else None
    )
    transport.write_report(b"\x10\x01\x02\x0a")
    assert transport.written == [b"\x10\x01\x02\x0a"]
    assert transport.wait_readable(0) is True
    assert transport.read_reports() == [b"\x0a\x02\x01\x10"]
    assert transport.wait_readable(0) is False
    transport.inject([b"\x11abc", b"\x10de"])
    assert transport.read_reports() == [b"\x11abc", b"\x10de"]
    transport.close()
