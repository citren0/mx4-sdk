"""A synchronous HID++ 2.0 device endpoint with feature discovery."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Self

from .errors import (
    DeviceDisconnected,
    DeviceNotFound,
    FeatureCallError,
    FeatureNotSupported,
    PermissionDenied,
    ProtocolError,
    ReceiverError,
    RequestTimeout,
    TransportError,
    UnsupportedResponse,
)
from .protocol import (
    DEFAULT_SOFTWARE_ID,
    ROOT_FEATURE_ID,
    ROOT_FEATURE_INDEX,
    Report,
    encode_report,
    error_for,
    parse_report,
)
from .transport import HidrawNode, HidrawTransport, list_hidpp_nodes

FEATURE_SET_ID = 0x0001


@dataclass(frozen=True)
class FeatureEntry:
    """One entry from the device's feature table."""

    index: int
    feature_id: int
    feature_type: int = 0
    version: int = 0


class HIDPPDevice:
    """One HID++ 2.0 device at a particular device index.

    All calls are synchronous and must be made from one thread. Notifications
    that arrive while a request is waiting are queued for
    :meth:`read_notifications` instead of being lost.
    """

    def __init__(
        self,
        transport: HidrawTransport | object,
        device_index: int,
        *,
        software_id: int = DEFAULT_SOFTWARE_ID,
        timeout: float = 1.5,
    ) -> None:
        if not 0 <= device_index <= 0xFF:
            raise ValueError(f"device_index out of range: {device_index}")
        if not 1 <= software_id <= 0x0F:
            raise ValueError(
                "software_id must be 1..15 (0 is reserved for notifications)"
            )
        self.transport = transport
        self.device_index = device_index
        self.software_id = software_id
        self.timeout = timeout
        self._supports_short = bool(getattr(transport, "supports_short", True))
        self.protocol_version: tuple[int, int] | None = None
        self._features: dict[int, FeatureEntry | None] = {
            ROOT_FEATURE_ID: FeatureEntry(ROOT_FEATURE_INDEX, ROOT_FEATURE_ID, 0, 0)
        }
        self._notifications: deque[Report] = deque(maxlen=512)
        self._closed = False

    # -- lifecycle ---------------------------------------------------------

    @property
    def path(self) -> str:
        return str(getattr(self.transport, "path", "<transport>"))

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            close = getattr(self.transport, "close", None)
            if close is not None:
                close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- raw requests ------------------------------------------------------

    def _check_open(self) -> None:
        if self._closed:
            raise DeviceDisconnected("device endpoint is closed")

    def _drain(self) -> None:
        """Read queued reports, keeping notifications and dropping stale replies."""
        for data in self.transport.read_reports():  # type: ignore[attr-defined]
            report = parse_report(data)
            if report.is_notification:
                self._notifications.append(report)

    def request(
        self,
        feature_index: int,
        function: int,
        params: bytes = b"",
        *,
        timeout: float | None = None,
        retries: int = 1,
        long: bool | None = None,
        feature_id: int | None = None,
    ) -> Report:
        """Send one feature request and wait for the matching reply.

        Before each attempt, already-queued reports are drained: notifications
        are kept and stale replies to an earlier timed-out request are
        discarded so they cannot be mistaken for this reply.
        """
        self._check_open()
        timeout = self.timeout if timeout is None else timeout
        attempts = max(1, retries)
        if long is None:
            long = len(params) > 3 or not self._supports_short
        elif not long and not self._supports_short:
            # Some direct Bluetooth links declare only the 20-byte report.
            long = True
        request_bytes = encode_report(
            self.device_index,
            feature_index,
            function,
            params,
            software_id=self.software_id,
            long=long,
        )
        request = parse_report(request_bytes)
        for attempt in range(attempts):
            self._drain()
            self.transport.write_report(request_bytes)  # type: ignore[attr-defined]
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if not self.transport.wait_readable(remaining):  # type: ignore[attr-defined]
                    break
                batch = self.transport.read_reports()  # type: ignore[attr-defined]
                if not batch:
                    continue
                for data in batch:
                    report = parse_report(data)
                    error = error_for(report, request)
                    if error is not None:
                        if isinstance(error, FeatureCallError):
                            raise FeatureCallError(error.code, feature_id, function)
                        raise error
                    if report.header_matches(request):
                        return report
                    if report.is_notification:
                        self._notifications.append(report)
                    # Replies carrying another client's software ID are not ours.
            if attempt + 1 >= attempts:
                raise RequestTimeout(
                    f"no reply from {self.path} device {self.device_index:#04x} "
                    f"feature index 0x{feature_index:04x} function {function} "
                    f"after {attempts} attempt(s) of {timeout:.2f}s"
                )
        raise AssertionError("unreachable")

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
        """Call ``function`` on the feature with protocol ID ``feature_id``."""
        index = self.feature_index(feature_id)
        return self.request(
            index,
            function,
            params,
            timeout=timeout,
            retries=retries,
            long=long,
            feature_id=feature_id,
        )

    # -- feature discovery -------------------------------------------------

    def ping(
        self,
        marker: int = 0x5A,
        *,
        timeout: float = 0.35,
        attempts: int = 2,
    ) -> bool:
        """Return True if a HID++ 2.0 device answers at this device index."""
        try:
            reply = self.request(
                ROOT_FEATURE_INDEX,
                1,
                bytes([0, 0, marker & 0xFF]),
                timeout=timeout,
                retries=max(1, attempts),
            )
        except (
            RequestTimeout,
            FeatureCallError,
            ReceiverError,
            TransportError,
            ProtocolError,
        ):
            return False
        if len(reply.payload) < 3 or reply.payload[2] != (marker & 0xFF):
            return False
        major, minor = reply.payload[0], reply.payload[1]
        if major or minor:
            self.protocol_version = (major, minor)
        return True

    def feature_entry(
        self, feature_id: int, *, refresh: bool = False
    ) -> FeatureEntry | None:
        """Look up a feature ID in the device's runtime feature table."""
        if not refresh and feature_id in self._features:
            return self._features[feature_id]
        reply = self.request(
            ROOT_FEATURE_INDEX,
            0,
            feature_id.to_bytes(2, "big"),
            retries=2,
            feature_id=ROOT_FEATURE_ID,
        )
        index = reply.payload[0]
        entry = None
        if index != 0:
            entry = FeatureEntry(index, feature_id, reply.payload[1], reply.payload[2])
        self._features[feature_id] = entry
        return entry

    def feature_index(self, feature_id: int) -> int:
        entry = self.feature_entry(feature_id)
        if entry is None:
            raise FeatureNotSupported(feature_id)
        return entry.index

    def has_feature(self, feature_id: int) -> bool:
        return self.feature_entry(feature_id) is not None

    def feature_version(self, feature_id: int) -> int:
        entry = self.feature_entry(feature_id)
        if entry is None:
            raise FeatureNotSupported(feature_id)
        return entry.version

    def feature_table(self) -> list[FeatureEntry]:
        """Enumerate the complete feature table through FeatureSet (0x0001)."""
        feature_set_index = self.feature_index(FEATURE_SET_ID)
        count_reply = self.request(
            feature_set_index, 0, feature_id=FEATURE_SET_ID, retries=2
        )
        count = count_reply.payload[0]
        entries: list[FeatureEntry] = []
        for index in range(1, count + 1):
            reply = self.request(
                feature_set_index,
                1,
                bytes([index, 0, 0]),
                feature_id=FEATURE_SET_ID,
                retries=2,
            )
            if len(reply.payload) < 4:
                raise UnsupportedResponse(
                    "FeatureSet getFeature reply is shorter than four bytes"
                )
            feature_id = int.from_bytes(reply.payload[0:2], "big")
            if feature_id == 0:
                continue
            entry = FeatureEntry(index, feature_id, reply.payload[2], reply.payload[3])
            self._features[feature_id] = entry
            entries.append(entry)
        return entries

    # -- notifications -----------------------------------------------------

    def read_notifications(self, timeout: float = 0.0) -> list[Report]:
        """Return unsolicited reports, optionally waiting up to ``timeout``.

        Replies addressed to other software IDs, and replies that arrive with
        no request outstanding, are discarded.
        """
        self._check_open()
        if not self._notifications:
            if timeout and timeout > 0:
                if self.transport.wait_readable(timeout):  # type: ignore[attr-defined]
                    self._drain()
            else:
                self._drain()
        out: list[Report] = []
        while self._notifications:
            out.append(self._notifications.popleft())
        return out


def _candidate_indexes(device_index: int | None) -> list[int]:
    if device_index is not None:
        return [device_index]
    # Direct Bluetooth first (one occupant), then the six receiver slots.
    return [0xFF, 1, 2, 3, 4, 5, 6]


def open_device(
    path: str = "auto",
    device_index: int | None = None,
    *,
    required_feature: int | None = 0x19B0,
    software_id: int = DEFAULT_SOFTWARE_ID,
    timeout: float = 1.5,
    ping_timeout: float = 0.35,
) -> HIDPPDevice:
    """Find and open a HID++ 2.0 device.

    With ``path="auto"`` every Logitech hidraw node exposing report ID 0x11 is
    probed. If ``device_index`` is None, index ``0xFF`` (direct Bluetooth) and
    receiver slots 1..6 are tried. When ``required_feature`` is set, only a
    device exposing that HID++ feature is returned; the default ``0x19B0`` is
    the MX Master 4 haptic feature.
    """
    explicit_path = path not in (None, "", "auto")
    nodes: list[HidrawNode]
    if explicit_path:
        nodes = [HidrawNode(str(path), "explicit hidraw path", 0x046D, 0)]
    else:
        nodes = list_hidpp_nodes()
    if not nodes:
        raise DeviceNotFound(
            "no Logitech HID++ hidraw node found. Is the mouse connected through "
            "Bluetooth or its Bolt receiver? Check `mx4 doctor`."
        )

    denied: list[PermissionDenied] = []
    saw_hidpp = False
    for node in nodes:
        try:
            transport = HidrawTransport(node.path, supports_short=node.supports_short)
        except PermissionDenied as exc:
            denied.append(exc)
            continue
        except TransportError:
            continue
        found: HIDPPDevice | None = None
        try:
            for index in _candidate_indexes(device_index):
                device = HIDPPDevice(
                    transport,
                    index,
                    software_id=software_id,
                    timeout=timeout,
                )
                if not device.ping(timeout=ping_timeout, attempts=2):
                    continue
                saw_hidpp = True
                try:
                    matches = required_feature is None or device.has_feature(
                        required_feature
                    )
                except ProtocolError:
                    continue
                if matches:
                    found = device
                    break
        finally:
            if found is None:
                transport.close()
        if found is not None:
            return found
    if denied and not saw_hidpp:
        raise denied[0]
    if saw_hidpp and required_feature is not None:
        raise DeviceNotFound(
            f"a HID++ device answered, but none exposed required feature 0x{required_feature:04x}"
        )
    raise DeviceNotFound(
        "Logitech HID++ hidraw node(s) found, but no device answered a HID++ ping. "
        "Try pressing a mouse button to wake it, or re-plug the receiver."
    )
