"""HID++ 2.0 framing and error decoding.

A report on the wire is::

    0x11 | device_index | feature_index | function:4 software_id:4 | 16 payload bytes

``0x10`` is the short form (3 payload bytes) and ``0x11`` the long form
(16 payload bytes). Feature indexes are runtime handles discovered from the
device; they are *not* feature IDs such as ``0x19B0``.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import FeatureCallError, ProtocolError, ReceiverError

VENDOR_ID = 0x046D
MX_MASTER_4_WPID = 0xB042
MX_MASTER_4_MODEL_ID = 0x2B042

REPORT_ID_SHORT = 0x10
REPORT_ID_LONG = 0x11
REPORT_ID_VERY_LONG = 0x12

SHORT_PAYLOAD_LEN = 3
LONG_PAYLOAD_LEN = 16

ROOT_FEATURE_INDEX = 0x00
ROOT_FEATURE_ID = 0x0000
ERROR_FEATURE_INDEX = 0xFF
HIDPP10_ERROR_FEATURE_INDEX = 0x8F

DEFAULT_SOFTWARE_ID = 0x0A

# HID++ 2.0 error codes.
ERR_UNKNOWN = 0x01
ERR_INVALID_ARGUMENT = 0x02
ERR_OUT_OF_RANGE = 0x03
ERR_HW_ERROR = 0x04
ERR_LOGITECH_INTERNAL = 0x05
ERR_INVALID_FEATURE_INDEX = 0x06
ERR_INVALID_FUNCTION_ID = 0x07
ERR_BUSY = 0x08
ERR_UNSUPPORTED = 0x09


@dataclass(frozen=True)
class Report:
    """One parsed HID++ report.

    ``payload`` is always padded to the width implied by ``report_id`` so
    callers can index fixed fields without bounds checks. ``raw`` is the
    complete report including its report ID.
    """

    report_id: int
    device_index: int
    feature_index: int
    function: int
    software_id: int
    payload: bytes
    raw: bytes

    @property
    def is_long(self) -> bool:
        return self.report_id == REPORT_ID_LONG

    @property
    def is_notification(self) -> bool:
        """Unsolicited device notifications use software ID 0."""
        return self.software_id == 0

    @property
    def transaction(self) -> int:
        """The function/software-id byte as it appears on the wire."""
        return ((self.function & 0x0F) << 4) | (self.software_id & 0x0F)

    def header_matches(self, request: Report) -> bool:
        return (
            self.device_index == request.device_index
            and self.feature_index == request.feature_index
            and self.function == request.function
            and self.software_id == request.software_id
        )

    def __str__(self) -> str:
        return (
            f"Report(0x{self.report_id:02x} dev={self.device_index:#04x} "
            f"feat={self.feature_index:#04x} fn={self.function} sw={self.software_id} "
            f"payload={self.payload.hex(' ')})"
        )


def parse_report(data: bytes | bytearray | memoryview) -> Report:
    """Parse one short or long HID++ report, including its report ID."""
    raw = bytes(data)
    if len(raw) < 4:
        raise ProtocolError(f"short HID++ report ({len(raw)} bytes)")
    report_id = raw[0]
    if report_id == REPORT_ID_SHORT:
        payload_len = SHORT_PAYLOAD_LEN
    elif report_id == REPORT_ID_LONG:
        payload_len = LONG_PAYLOAD_LEN
    else:
        raise ProtocolError(f"unsupported HID++ report ID 0x{report_id:02x}")
    if len(raw) < 4 + payload_len:
        raise ProtocolError(
            f"truncated HID++ report: expected {4 + payload_len} bytes, got {len(raw)}"
        )
    payload = raw[4 : 4 + payload_len]
    return Report(
        report_id=report_id,
        device_index=raw[1],
        feature_index=raw[2],
        function=raw[3] >> 4,
        software_id=raw[3] & 0x0F,
        payload=payload,
        raw=raw[: 4 + payload_len],
    )


def encode_report(
    device_index: int,
    feature_index: int,
    function: int,
    params: bytes = b"",
    *,
    software_id: int = DEFAULT_SOFTWARE_ID,
    long: bool | None = None,
) -> bytes:
    """Build a HID++ 2.0 report ready to write to hidraw.

    ``long=None`` selects the short report when the parameters fit in three
    bytes and the long report otherwise. Pass ``long=True`` to force a long
    report for a short function.
    """
    for name, value in (
        ("device_index", device_index),
        ("feature_index", feature_index),
    ):
        if not 0 <= value <= 0xFF:
            raise ValueError(f"{name} out of range: {value}")
    if not 0 <= function <= 0x0F:
        raise ValueError(f"function out of range: {function}")
    if not 0 <= software_id <= 0x0F:
        raise ValueError(f"software_id out of range: {software_id}")
    params = bytes(params)
    if long is None:
        long = len(params) > SHORT_PAYLOAD_LEN
    payload_len = LONG_PAYLOAD_LEN if long else SHORT_PAYLOAD_LEN
    if len(params) > payload_len:
        raise ValueError(
            f"{len(params)} parameter bytes do not fit in a {'long' if long else 'short'} report"
        )
    report_id = REPORT_ID_LONG if long else REPORT_ID_SHORT
    return bytes(
        [report_id, device_index, feature_index, ((function & 0x0F) << 4) | software_id]
    ) + params.ljust(payload_len, b"\x00")


def feature_error_for(report: Report, request: Report) -> FeatureCallError | None:
    """Decode a HID++ 2.0 error reply that names ``request``, if any.

    An error reply sets the feature index to ``0xFF``, moves the request's
    feature index into the function/software-id byte, and carries the
    request's transaction byte followed by the error code.
    """
    if report.feature_index != ERROR_FEATURE_INDEX:
        return None
    if report.device_index != request.device_index:
        return None
    if report.transaction != request.feature_index:
        return None
    if report.payload[0] != request.transaction:
        return None
    return FeatureCallError(report.payload[1])


def receiver_error_for(report: Report, request: Report) -> ReceiverError | None:
    """Decode a HID++ 1.0-style receiver error (sub-ID ``0x8F``), if any."""
    if (
        report.report_id != REPORT_ID_SHORT
        or report.feature_index != HIDPP10_ERROR_FEATURE_INDEX
    ):
        return None
    if report.device_index != request.device_index:
        return None
    if report.transaction != request.feature_index:
        return None
    if report.payload[0] != request.transaction:
        return None
    return ReceiverError(report.payload[1])


def error_for(
    report: Report, request: Report
) -> FeatureCallError | ReceiverError | None:
    """Return whichever HID++ error reply corresponds to ``request``."""
    return feature_error_for(report, request) or receiver_error_for(report, request)


def make_error_report(
    request: Report,
    code: int,
    *,
    device_index: int | None = None,
    long: bool = False,
) -> bytes:
    """Construct an error reply for tests and mock devices."""
    return encode_report(
        request.device_index if device_index is None else device_index,
        ERROR_FEATURE_INDEX,
        request.feature_index >> 4,
        bytes([request.transaction, code, 0]),
        software_id=request.feature_index & 0x0F,
        long=long,
    )


def make_receiver_error_report(request: Report, code: int) -> bytes:
    """Construct a HID++ 1.0 receiver error reply for tests and mock devices."""
    return encode_report(
        request.device_index,
        HIDPP10_ERROR_FEATURE_INDEX,
        request.feature_index >> 4,
        bytes([request.transaction, code, 0]),
        software_id=request.feature_index & 0x0F,
        long=False,
    )
