from __future__ import annotations

import pytest

from mx4.errors import FeatureCallError, ProtocolError, ReceiverError
from mx4.protocol import (
    ERROR_FEATURE_INDEX,
    HIDPP10_ERROR_FEATURE_INDEX,
    REPORT_ID_LONG,
    REPORT_ID_SHORT,
    encode_report,
    error_for,
    feature_error_for,
    make_error_report,
    make_receiver_error_report,
    parse_report,
    receiver_error_for,
)


def test_short_report_round_trips_with_exact_framing():
    data = encode_report(0x01, 0x0B, 4, bytes([0x05]), software_id=0x0A)
    assert data == bytes([0x10, 0x01, 0x0B, 0x4A, 0x05, 0x00, 0x00])
    parsed = parse_report(data)
    assert parsed.report_id == REPORT_ID_SHORT
    assert (
        parsed.device_index,
        parsed.feature_index,
        parsed.function,
        parsed.software_id,
    ) == (1, 0x0B, 4, 0x0A)
    assert parsed.payload == bytes([0x05, 0, 0])
    assert not parsed.is_long
    assert not parsed.is_notification


def test_long_report_round_trips_with_exact_framing():
    payload = bytes(range(16))
    data = encode_report(0xFF, 0x0D, 3, payload, software_id=0x0A, long=True)
    assert data == bytes([0x11, 0xFF, 0x0D, 0x3A]) + payload
    parsed = parse_report(data)
    assert parsed.report_id == REPORT_ID_LONG
    assert parsed.is_long
    assert parsed.payload == payload
    assert parsed.raw == data


def test_auto_report_width_uses_short_up_to_three_bytes_and_long_after():
    assert encode_report(1, 2, 3, b"\x01\x02\x03")[0] == REPORT_ID_SHORT
    assert encode_report(1, 2, 3, b"\x01\x02\x03\x04")[0] == REPORT_ID_LONG
    assert encode_report(1, 2, 3, b"\x01", long=True) == bytes(
        [0x11, 1, 2, 0x3A, 1]
    ) + bytes(15)


def test_encode_rejects_oversized_parameters_and_out_of_range_header_values():
    with pytest.raises(ValueError):
        encode_report(1, 2, 3, bytes(17), long=True)
    with pytest.raises(ValueError):
        encode_report(1, 2, 3, bytes(4), long=False)
    with pytest.raises(ValueError):
        encode_report(0x100, 0, 0)
    with pytest.raises(ValueError):
        encode_report(1, 0x100, 0)
    with pytest.raises(ValueError):
        encode_report(1, 0, 0x10)
    with pytest.raises(ValueError):
        encode_report(1, 0, 0, software_id=0x10)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x10\x01\x02",
        b"\x11\x01\x02\x3a" + bytes(10),
        b"\x12" + bytes(20),
    ],
)
def test_malformed_reports_raise_protocol_error(data):
    with pytest.raises(ProtocolError):
        parse_report(data)


def test_short_and_long_reports_pad_payloads_to_their_wire_width():
    short = parse_report(bytes([0x10, 1, 2, 0x0A, 9]) + b"\x00\x00")
    assert short.payload == b"\x09\x00\x00"
    long = parse_report(bytes([0x11, 1, 2, 0x0A, 9]) + bytes(15))
    assert long.payload == b"\x09" + bytes(15)


def test_notification_flag_is_software_id_zero():
    assert parse_report(bytes([0x10, 1, 2, 0x00, 0, 0, 0])).is_notification
    assert not parse_report(bytes([0x10, 1, 2, 0x0A, 0, 0, 0])).is_notification


def test_feature_error_matches_the_request_that_caused_it():
    request = parse_report(encode_report(0x01, 0x0B, 4, bytes([5]), software_id=0x0A))
    error = parse_report(make_error_report(request, 0x02))
    assert error.feature_index == ERROR_FEATURE_INDEX
    assert error.device_index == 1
    assert error.transaction == 0x0B
    assert error.payload[0] == 0x4A
    decoded = feature_error_for(error, request)
    assert isinstance(decoded, FeatureCallError)
    assert decoded.code == 0x02
    via_dispatch = error_for(error, request)
    assert isinstance(via_dispatch, FeatureCallError)
    assert via_dispatch.code == decoded.code
    assert error.transaction == request.feature_index


def test_feature_error_for_another_request_is_not_attributed():
    request = parse_report(encode_report(0x01, 0x0B, 4, bytes([5]), software_id=0x0A))
    error = parse_report(make_error_report(request, 0x02))
    assert (
        feature_error_for(
            error,
            parse_report(encode_report(0x01, 0x0C, 4, bytes([5]), software_id=0x0A)),
        )
        is None
    )
    assert (
        feature_error_for(
            error,
            parse_report(encode_report(0x02, 0x0B, 4, bytes([5]), software_id=0x0A)),
        )
        is None
    )
    assert (
        feature_error_for(
            error,
            parse_report(encode_report(0x01, 0x0B, 3, bytes([5]), software_id=0x0A)),
        )
        is None
    )
    assert (
        feature_error_for(
            error,
            parse_report(encode_report(0x01, 0x0B, 4, bytes([5]), software_id=0x0B)),
        )
        is None
    )


def test_a_success_reply_is_not_an_error():
    request = parse_report(encode_report(0x01, 0x0B, 4, bytes([5]), software_id=0x0A))
    success = parse_report(encode_report(0x01, 0x0B, 4, bytes([5]), software_id=0x0A))
    assert feature_error_for(success, request) is None
    assert error_for(success, request) is None


def test_receiver_error_uses_the_hidpp10_sub_id():
    request = parse_report(
        encode_report(0x03, 0x0D, 3, bytes(16), software_id=0x0A, long=True)
    )
    data = make_receiver_error_report(request, 0x04)
    assert data[0] == REPORT_ID_SHORT
    assert data[2] == HIDPP10_ERROR_FEATURE_INDEX
    decoded = receiver_error_for(parse_report(data), request)
    assert isinstance(decoded, ReceiverError)
    assert decoded.code == 0x04


def test_long_feature_error_is_still_decoded():
    request = parse_report(
        encode_report(0x03, 0x0D, 3, bytes(16), software_id=0x0A, long=True)
    )
    data = make_error_report(request, 0x09, long=True)
    assert data[0] == REPORT_ID_LONG
    decoded = feature_error_for(parse_report(data), request)
    assert isinstance(decoded, FeatureCallError)
    assert decoded.code == 0x09
