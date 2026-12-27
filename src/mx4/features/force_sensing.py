"""Force Sensing Button feature ``0x19C0``.

The MX Master 4's thumb-rest Sense Panel has a configurable press threshold.
Metadata layout (long reply to function 1)::

    flags:u16  default:u16  maximum:u16  minimum:u16

Thresholds are device-specific raw units, not percentages or gram-force.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import ReadOnlyError, UnsupportedResponse

FEATURE_ID = 0x19C0
FEATURE_NAME = "ForceSensingButton"
CAPABILITY_CHANGEABLE = 1 << 0


@dataclass(frozen=True)
class ForceButtonInfo:
    index: int
    capabilities: int
    default: int
    minimum: int
    maximum: int
    current: int

    @property
    def changeable(self) -> bool:
        return bool(self.capabilities & CAPABILITY_CHANGEABLE)


class ForceSensingFeature:
    """Typed access to feature ``0x19C0``."""

    FEATURE_ID = FEATURE_ID

    def __init__(self, device: object) -> None:
        self._device = device

    def _call(self, function: int, params: bytes = b"") -> bytes:
        return bytes(self._device.call(FEATURE_ID, function, params).payload)  # type: ignore[attr-defined]

    def count(self) -> int:
        return self._call(0)[0]

    def get_threshold(self, index: int = 0) -> int:
        payload = self._call(2, bytes([index, 0, 0]))
        return int.from_bytes(payload[0:2], "big")

    def info(self, index: int = 0) -> ForceButtonInfo:
        reply = self._device.call(FEATURE_ID, 1, bytes([index, 0, 0]))  # type: ignore[attr-defined]
        if not reply.is_long:
            raise UnsupportedResponse(
                "ForceSensingButton metadata reply must be a long report"
            )
        payload = reply.payload
        capabilities = int.from_bytes(payload[0:2], "big")
        default = int.from_bytes(payload[2:4], "big")
        maximum = int.from_bytes(payload[4:6], "big")
        minimum = int.from_bytes(payload[6:8], "big")
        if maximum < minimum or not minimum <= default <= maximum:
            raise UnsupportedResponse(
                f"impossible force threshold range min={minimum} default={default} max={maximum}"
            )
        return ForceButtonInfo(
            index=index,
            capabilities=capabilities,
            default=default,
            minimum=minimum,
            maximum=maximum,
            current=self.get_threshold(index),
        )

    def set_threshold(self, value: int, index: int = 0) -> int:
        """Set the activation threshold and return the value read back.

        Raises :class:`ReadOnlyError` when the button is not changeable and
        :class:`ValueError` when ``value`` is outside its reported range.
        """
        info = self.info(index)
        if not info.changeable:
            raise ReadOnlyError(f"force button {index} is read-only")
        if not info.minimum <= int(value) <= info.maximum:
            raise ValueError(
                f"force threshold {value} is outside {info.minimum}..{info.maximum}"
            )
        self._call(3, bytes([index]) + int(value).to_bytes(2, "big"))
        return self.get_threshold(index)
