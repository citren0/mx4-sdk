"""Test doubles shared by the unit tests (no hardware access)."""

from __future__ import annotations

from collections import deque
from typing import Any

from mx4.protocol import (
    DEFAULT_SOFTWARE_ID,
    REPORT_ID_LONG,
    REPORT_ID_SHORT,
    Report,
    parse_report,
)


def report(
    function: int,
    payload: bytes = b"",
    *,
    feature_index: int = 0x05,
    device_index: int = 0x01,
    software_id: int = DEFAULT_SOFTWARE_ID,
    long: bool = False,
) -> Report:
    """Build a parsed Report for feature wrapper tests."""
    width = 16 if long else 3
    if len(payload) > width:
        raise ValueError("payload too large")
    report_id = REPORT_ID_LONG if long else REPORT_ID_SHORT
    padded = payload.ljust(width, b"\x00")
    raw = (
        bytes(
            [
                report_id,
                device_index,
                feature_index,
                ((function & 0xF) << 4) | software_id,
            ]
        )
        + padded
    )
    return Report(
        report_id=report_id,
        device_index=device_index,
        feature_index=feature_index,
        function=function,
        software_id=software_id,
        payload=padded,
        raw=raw,
    )


def raw_response(
    request: Report,
    payload: bytes = b"",
    *,
    long: bool = False,
    software_id: int | None = None,
) -> bytes:
    """Encode a success reply matching a parsed request."""
    width = 16 if long else 3
    report_id = REPORT_ID_LONG if long else REPORT_ID_SHORT
    sw = request.software_id if software_id is None else software_id
    return bytes(
        [
            report_id,
            request.device_index,
            request.feature_index,
            ((request.function & 0xF) << 4) | sw,
        ]
    ) + bytes(payload).ljust(width, b"\x00")


def raw_error(request: Report, code: int) -> bytes:
    """Encode a HID++ 2.0 error reply for ``request``."""
    return bytes(
        [
            REPORT_ID_SHORT,
            request.device_index,
            0xFF,
            request.feature_index,  # function/software byte of the error carries the feature index
            request.transaction,
            code,
            0,
        ]
    )


class FakeFeatureDevice:
    """Duck-typed HIDPPDevice for testing feature wrappers in isolation."""

    def __init__(
        self, *, device_index: int = 0x01, software_id: int = DEFAULT_SOFTWARE_ID
    ) -> None:
        self.device_index = device_index
        self.software_id = software_id
        self.path = "/dev/hidraw4"
        self.protocol_version = (4, 5)
        self.responses: dict[tuple[int, int], deque[Any]] = {}
        self.calls: list[tuple[int, int, bytes, bool | None]] = []
        self.feature_indexes: dict[int, int] = {
            0x0001: 0x01,
            0x0003: 0x02,
            0x0005: 0x03,
            0x1004: 0x09,
            0x19B0: 0x0B,
            0x19C0: 0x0C,
            0x1B04: 0x0D,
        }

    def queue(
        self,
        feature_id: int,
        function: int,
        payload: bytes = b"",
        *,
        long: bool = False,
    ) -> None:
        self.responses.setdefault((feature_id, function), deque()).append(
            (bytes(payload), long)
        )

    def feature_index(self, feature_id: int) -> int:
        return self.feature_indexes[feature_id]

    def close(self) -> None:
        return None

    def feature_table(self):
        from mx4.device import FeatureEntry

        return [
            FeatureEntry(index=index, feature_id=feature_id, version=3)
            for feature_id, index in sorted(
                self.feature_indexes.items(), key=lambda item: item[1]
            )
        ]

    def call(
        self,
        feature_id: int,
        function: int,
        params: bytes = b"",
        *,
        timeout: float | None = None,
        retries: int = 1,
        long: bool | None = None,
    ) -> Report:
        params = bytes(params)
        self.calls.append((feature_id, function, params, long))
        queue = self.responses.get((feature_id, function))
        if not queue:
            raise AssertionError(
                f"unexpected call feature 0x{feature_id:04x} function {function} params={params!r}"
            )
        payload, reply_long = queue.popleft()
        return report(
            function,
            payload,
            feature_index=self.feature_index(feature_id),
            device_index=self.device_index,
            software_id=self.software_id,
            long=reply_long,
        )


def last_call(device: FakeFeatureDevice) -> tuple[int, int, bytes, bool | None]:
    return device.calls[-1]


def request_of(data: bytes) -> Report:
    return parse_report(data)
