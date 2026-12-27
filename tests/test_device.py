from __future__ import annotations

import pytest
from helpers import raw_error, raw_response

from mx4 import device as device_module
from mx4.device import HIDPPDevice, open_device
from mx4.errors import (
    DeviceNotFound,
    FeatureCallError,
    FeatureNotSupported,
    PermissionDenied,
    ReceiverError,
    RequestTimeout,
)
from mx4.protocol import make_receiver_error_report, parse_report
from mx4.transport import HidrawNode, MockTransport

FEATURES = {
    0x0001: 1,  # FeatureSet
    0x0003: 2,  # DeviceInformation
    0x0005: 3,  # DeviceName
    0x1004: 4,  # UnifiedBattery
    0x19B0: 5,  # HapticFeedback
    0x19C0: 6,  # ForceSensingButton
    0x1B04: 7,  # ReprogControlsV4
}
INDEX_TO_FEATURE = {index: feature for feature, index in FEATURES.items()}


def make_responder(
    *, respond_at: int | None = None, features: dict[int, int] = FEATURES
):
    index_to_feature = {index: feature for feature, index in features.items()}
    count = len(features)

    def responder(data: bytes) -> bytes | list[bytes]:
        request = parse_report(data)
        if respond_at is not None and request.device_index != respond_at:
            return raw_error(request, 0x09)
        if request.feature_index == 0:
            if request.function == 1:  # ping
                return raw_response(request, bytes([4, 5, request.payload[2]]))
            if request.function == 0:  # getFeature
                feature_id = int.from_bytes(request.payload[0:2], "big")
                return raw_response(
                    request, bytes([features.get(feature_id, 0), 0x00, 0x03])
                )
        if request.feature_index == 1 and request.function == 0:
            return raw_response(request, bytes([count]))
        if request.feature_index == 1 and request.function == 1:
            feature_id = index_to_feature.get(request.payload[0], 0)
            return raw_response(
                request, feature_id.to_bytes(2, "big") + bytes([0, 3]), long=True
            )
        return raw_error(request, 0x07)

    return responder


def test_ping_records_protocol_version_and_sends_short_report():
    transport = MockTransport(make_responder())
    device = HIDPPDevice(transport, 0xFF)
    assert device.ping(marker=0x5A, timeout=0.1, attempts=1) is True
    assert device.protocol_version == (4, 5)
    assert transport.written == [bytes([0x10, 0xFF, 0x00, 0x1A, 0x00, 0x00, 0x5A])]


def test_ping_returns_false_on_wrong_marker_and_errors():
    def wrong_marker(data):
        request = parse_report(data)
        return raw_response(request, bytes([4, 5, 0x00]))

    device = HIDPPDevice(MockTransport(wrong_marker), 1)
    assert device.ping(timeout=0.01, attempts=1) is False
    assert device.protocol_version is None

    device = HIDPPDevice(
        MockTransport(lambda data: raw_error(parse_report(data), 0x09)), 1
    )
    assert device.ping(timeout=0.01, attempts=1) is False

    device = HIDPPDevice(MockTransport(), 1)
    assert device.ping(timeout=0.01, attempts=1) is False


def test_request_timeout_retries_and_reports_detail():
    transport = MockTransport(None)
    device = HIDPPDevice(transport, 1, timeout=0.01)
    with pytest.raises(RequestTimeout) as info:
        device.request(5, 4, b"\x05", timeout=0.01, retries=2)
    assert "feature index 0x0005" in str(info.value)
    assert len(transport.written) == 2


def test_feature_error_includes_feature_and_function_context():
    device = HIDPPDevice(MockTransport(make_responder()), 1)
    with pytest.raises(FeatureCallError) as info:
        device.call(0x19B0, 4, b"\x05")
    assert info.value.code == 0x07
    assert info.value.feature_id == 0x19B0
    assert info.value.function == 4
    assert "INVALID_FUNCTION_ID" in str(info.value)


def test_receiver_error_is_raised_for_offline_slot():
    # Force the receiver's 0x8F error shape for a request to the haptic feature.
    def receiver_responder(data):
        return make_receiver_error_report(parse_report(data), 0x04)

    device = HIDPPDevice(MockTransport(receiver_responder), 1)
    # Prime the feature cache so the call goes straight to the haptic feature.
    from mx4.device import FeatureEntry

    device._features[0x19B0] = FeatureEntry(5, 0x19B0, 0, 3)
    with pytest.raises(ReceiverError) as info:
        device.call(0x19B0, 4, b"\x05")
    assert info.value.code == 0x04


def test_notification_arriving_before_reply_is_queued_not_lost():
    notification = (
        bytes([0x11, 0x01, 0x07, 0x00]) + (0x01A0).to_bytes(2, "big") + bytes(14)
    )

    def responder(data):
        request = parse_report(data)
        return [notification, raw_response(request, b"\x01\x00\x00\x00", long=True)]

    device = HIDPPDevice(MockTransport(responder), 1)
    reply = device.request(5, 4, b"\x05")
    assert reply.payload[0] == 1
    notifications = device.read_notifications(timeout=0)
    assert len(notifications) == 1
    assert notifications[0].software_id == 0
    assert notifications[0].feature_index == 7
    assert notifications[0].payload[0:2] == (0x01A0).to_bytes(2, "big")
    assert device.read_notifications(timeout=0) == []


def test_stale_reply_queued_before_request_is_discarded():
    def responder(data):
        request = parse_report(data)
        return raw_response(request, b"\x07\x00\x00", long=False)

    transport = MockTransport(responder)
    device = HIDPPDevice(transport, 1)
    stale = bytes([0x11, 0x01, 0x05, 0x1A]) + bytes([0x99]) + bytes(15)
    transport.inject(stale)
    reply = device.request(5, 1, timeout=0.05)
    assert reply.payload[0] == 0x07
    assert len(transport.written) == 1


def test_feature_lookup_is_cached_and_feature_table_enumerates_everything():
    transport = MockTransport(make_responder())
    device = HIDPPDevice(transport, 1)
    assert device.feature_index(0x19B0) == 5
    written = len(transport.written)
    assert device.feature_index(0x19B0) == 5
    assert len(transport.written) == written  # cache hit sends no packet
    with pytest.raises(FeatureNotSupported):
        device.feature_index(0x9999)
    entries = device.feature_table()
    assert [(entry.index, entry.feature_id) for entry in entries] == [
        (1, 0x0001),
        (2, 0x0003),
        (3, 0x0005),
        (4, 0x1004),
        (5, 0x19B0),
        (6, 0x19C0),
        (7, 0x1B04),
    ]
    assert all(entry.version == 3 for entry in entries)
    assert device.feature_version(0x1B04) == 3


def test_has_feature_returns_false_for_absent_feature():
    device = HIDPPDevice(MockTransport(make_responder()), 1)
    assert device.has_feature(0x19B0)
    assert not device.has_feature(0xDEAD)


def test_open_device_direct_bluetooth(monkeypatch):
    node = HidrawNode("/dev/hidraw9", "Logitech MX Master 4", 0x046D, 0xB042)

    class DirectTransport(MockTransport):
        def __init__(self, path: str, **kwargs) -> None:
            super().__init__(make_responder(respond_at=0xFF))
            self.path = path

    monkeypatch.setattr(device_module, "list_hidpp_nodes", lambda: [node])
    monkeypatch.setattr(device_module, "HidrawTransport", DirectTransport)
    device = open_device()
    assert device.device_index == 0xFF
    assert device.path == "/dev/hidraw9"
    assert device.protocol_version == (4, 5)
    assert device.read_notifications(timeout=0) == []


def test_open_device_receiver_slot_three(monkeypatch):
    node = HidrawNode("/dev/hidraw4", "Logitech Bolt Receiver", 0x046D, 0xC548)

    class ReceiverTransport(MockTransport):
        def __init__(self, path: str, **kwargs) -> None:
            super().__init__(make_responder(respond_at=3))
            self.path = path

    monkeypatch.setattr(device_module, "list_hidpp_nodes", lambda: [node])
    monkeypatch.setattr(device_module, "HidrawTransport", ReceiverTransport)
    device = open_device()
    assert device.device_index == 3
    assert device.path == "/dev/hidraw4"


def test_open_device_without_required_feature_raises_not_found(monkeypatch):
    node = HidrawNode("/dev/hidraw4", "Receiver", 0x046D, 0xC548)
    features_without_haptics = {
        key: value for key, value in FEATURES.items() if key != 0x19B0
    }

    class NoHaptics(MockTransport):
        def __init__(self, path: str, **kwargs) -> None:
            super().__init__(
                make_responder(respond_at=0xFF, features=features_without_haptics)
            )
            self.path = path

    monkeypatch.setattr(device_module, "list_hidpp_nodes", lambda: [node])
    monkeypatch.setattr(device_module, "HidrawTransport", NoHaptics)
    with pytest.raises(DeviceNotFound) as info:
        open_device()
    assert "0x19b0" in str(info.value)


def test_open_device_no_nodes_raises_not_found(monkeypatch):
    monkeypatch.setattr(device_module, "list_hidpp_nodes", list)
    with pytest.raises(DeviceNotFound):
        open_device()


def test_open_device_permission_denied_is_surfaced(monkeypatch):
    node = HidrawNode("/dev/hidraw4", "Receiver", 0x046D, 0xC548)

    class DeniedTransport:
        def __init__(self, path: str, **kwargs) -> None:
            raise PermissionDenied(f"denied {path}")

    monkeypatch.setattr(device_module, "list_hidpp_nodes", lambda: [node])
    monkeypatch.setattr(device_module, "HidrawTransport", DeniedTransport)
    with pytest.raises(PermissionDenied):
        open_device()


def test_transport_without_short_report_widens_requests_to_long_reports():
    class ShortlessTransport(MockTransport):
        supports_short = False

        def __init__(self):
            super().__init__(make_responder())
            self.supports_short = False

    transport = ShortlessTransport()
    device = HIDPPDevice(transport, 0xFF)
    assert device.ping(timeout=0.05, attempts=1) is True
    assert transport.written[0][0] == 0x11
    assert len(transport.written[0]) == 20
