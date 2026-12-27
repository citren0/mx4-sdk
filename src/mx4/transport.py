"""hidraw transport and Linux device discovery.

The HID++ vendor interface is exposed as a ``/dev/hidrawN`` node. A receiver
(Logi Bolt or Unifying) multiplexes up to six paired devices behind that one
node using the HID++ device index; a directly connected Bluetooth device uses
device index ``0xFF``.
"""

from __future__ import annotations

import os
import select
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from .errors import DeviceDisconnected, PermissionDenied, TransportError
from .protocol import REPORT_ID_LONG, REPORT_ID_SHORT, VENDOR_ID

SYSFS_HIDRAW = Path("/sys/class/hidraw")
HIDPP_LONG_REPORT_DESCRIPTOR = b"\x85\x11"

_REPORT_ID_PATTERN = (REPORT_ID_SHORT, REPORT_ID_LONG)


@dataclass(frozen=True)
class HidrawNode:
    """A Logitech hidraw node that declares the HID++ long report."""

    path: str
    name: str
    vendor_id: int
    product_id: int
    serial: str | None = None
    supports_short: bool = True

    @property
    def is_mx_master_4_name(self) -> bool:
        return "mx master 4" in self.name.lower()


def parse_uevent(text: str) -> dict[str, str]:
    """Parse a sysfs ``uevent`` file into a key/value mapping."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def parse_hid_id(hid_id: str) -> tuple[int, int, int]:
    """Parse ``HID_ID`` (``bus:vendor:product``) into three integers."""
    parts = hid_id.split(":")
    if len(parts) != 3:
        raise ValueError(f"malformed HID_ID: {hid_id!r}")
    return int(parts[0], 16), int(parts[1], 16), int(parts[2], 16)


def descriptor_has_hidpp_long_report(descriptor: bytes) -> bool:
    """True when a HID report descriptor declares report ID 0x11."""
    return HIDPP_LONG_REPORT_DESCRIPTOR in descriptor


def read_sysfs_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def list_hidpp_nodes(root: Path = SYSFS_HIDRAW) -> list[HidrawNode]:
    """List Logitech hidraw nodes whose descriptor contains the HID++ long report.

    ``root`` is injectable so tests can use a temporary sysfs-shaped tree.
    Nodes that cannot be inspected are skipped; no attempt is made to open
    ``/dev/hidraw*`` here, so permission problems are reported later with a
    useful error instead of silently hiding the device.
    """
    nodes: list[HidrawNode] = []
    for node_dir in sorted(root.glob("hidraw*")):
        if not node_dir.is_dir():
            continue
        device_dir = node_dir / "device"
        uevent = read_sysfs_text(device_dir / "uevent")
        descriptor_path = device_dir / "report_descriptor"
        if uevent is None or not descriptor_path.is_file():
            continue
        try:
            info = parse_uevent(uevent)
            _, vendor, product = parse_hid_id(info.get("HID_ID", ""))
        except (ValueError, IndexError):
            continue
        if vendor != VENDOR_ID:
            continue
        try:
            descriptor = descriptor_path.read_bytes()
        except OSError:
            continue
        if not descriptor_has_hidpp_long_report(descriptor):
            continue
        nodes.append(
            HidrawNode(
                path=str(Path("/dev") / node_dir.name),
                name=info.get("HID_NAME", "Logitech HID++ device"),
                vendor_id=vendor,
                product_id=product,
                serial=info.get("HID_UNIQ") or None,
                supports_short=b"\x85\x10" in descriptor,
            )
        )
    return nodes


class HidrawTransport:
    """Non-blocking read/write access to one ``/dev/hidrawN`` node."""

    def __init__(
        self, path: str | os.PathLike[str], *, supports_short: bool = True
    ) -> None:
        self.path = str(path)
        self.supports_short = supports_short
        flags = os.O_RDWR | os.O_NONBLOCK
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        try:
            self.fd = os.open(self.path, flags)
        except PermissionError as exc:
            raise PermissionDenied(
                f"cannot open {self.path}: permission denied. Install the udev rule "
                "(packaging/udev/99-mx4.rules), then re-plug the mouse or receiver."
            ) from exc
        except FileNotFoundError as exc:
            raise TransportError(f"cannot open {self.path}: no such device") from exc
        except OSError as exc:
            raise TransportError(f"cannot open {self.path}: {exc}") from exc

    def fileno(self) -> int:
        return self.fd

    def write_report(self, report: bytes) -> None:
        view = memoryview(report)
        deadline = time.monotonic() + 1.0
        while view:
            try:
                written = os.write(self.fd, view)
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TransportError(f"timed out writing to {self.path}") from None
                select.select([], [self.fd], [], 0.1)
                continue
            except OSError as exc:
                raise TransportError(f"write to {self.path} failed: {exc}") from exc
            if written <= 0:
                raise TransportError(f"write to {self.path} made no progress")
            view = view[written:]

    def read_reports(self) -> list[bytes]:
        """Read every report currently queued on the node without blocking."""
        reports: list[bytes] = []
        for _ in range(64):
            try:
                data = os.read(self.fd, 64)
            except BlockingIOError:
                break
            except OSError as exc:
                raise TransportError(f"read from {self.path} failed: {exc}") from exc
            if not data:
                raise DeviceDisconnected(
                    f"{self.path} returned EOF (device unplugged?)"
                )
            reports.append(data)
        return reports

    def wait_readable(self, timeout: float | None) -> bool:
        try:
            ready, _, _ = select.select([self.fd], [], [], timeout)
        except (OSError, ValueError) as exc:
            raise TransportError(f"select on {self.path} failed: {exc}") from exc
        return bool(ready)

    def close(self) -> None:
        fd = getattr(self, "fd", None)
        if fd is not None:
            self.fd = None  # type: ignore[assignment]
            try:
                os.close(fd)
            except OSError:
                pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


class MockTransport:
    """In-memory transport with a request/response callback.

    ``responder(report_bytes)`` may return one report, an iterable of reports,
    or ``None``. It runs synchronously from :meth:`write_report`, which makes
    tests deterministic without threads or sleeps.
    """

    def __init__(
        self,
        responder: Callable[[bytes], bytes | Iterable[bytes] | None] | None = None,
    ) -> None:
        self.path = "mock://hidpp"
        self.supports_short = True
        self.responder = responder
        self.written: list[bytes] = []
        self.incoming: deque[bytes] = deque()

    def fileno(self) -> int:
        return -1

    def write_report(self, report: bytes) -> None:
        self.written.append(bytes(report))
        if self.responder is not None:
            response = self.responder(bytes(report))
            if response is None:
                return
            if isinstance(response, (bytes, bytearray, memoryview)):
                self.incoming.append(bytes(response))
            else:
                self.incoming.extend(bytes(item) for item in response)

    def inject(self, report: bytes | Iterable[bytes]) -> None:
        """Queue an unsolicited report (or several) as if the device sent it."""
        if isinstance(report, (bytes, bytearray, memoryview)):
            self.incoming.append(bytes(report))
        else:
            self.incoming.extend(bytes(item) for item in report)

    def read_reports(self) -> list[bytes]:
        reports = list(self.incoming)
        self.incoming.clear()
        return reports

    def wait_readable(self, timeout: float | None) -> bool:
        # Never sleep in tests: an empty queue means the timeout elapsed.
        return bool(self.incoming)

    def close(self) -> None:
        return None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
