"""Haptic feedback feature ``0x19B0``.

Reverse-engineered (not documented by Logitech) and cross-checked against
Solaar, OpenLogi, logi-tune-linux, and mx4_linux. Functions:

===  ===========================  ==========================================
0    getCapabilities              bytes 4..8 are a big-endian waveform mask
1    getHapticConfig              flags, intensity 0..100, (step<<4)|count
2    setHapticConfig              flags, intensity 0..100, 0 -> returns config
3    getHapticInfo                reply byte 0 is 0 when playback is allowed
4    playWaveform                 waveform ID -> echoes the request payload
===  ===========================  ==========================================
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import IntEnum

from ..errors import UnsupportedResponse

FEATURE_ID = 0x19B0
FEATURE_NAME = "HapticFeedback"

FLAG_ENABLED = 1 << 0
FLAG_POWER_SAVE = 1 << 1


class Waveform(IntEnum):
    """The 16 waveform IDs understood by MX Master 4 firmware."""

    SHARP_STATE_CHANGE = 0x00
    DAMP_STATE_CHANGE = 0x01
    SHARP_COLLISION = 0x02
    DAMP_COLLISION = 0x03
    SUBTLE_COLLISION = 0x04
    HAPPY_ALERT = 0x05
    ANGRY_ALERT = 0x06
    COMPLETED = 0x07
    SQUARE = 0x08
    WAVE = 0x09
    FIREWORK = 0x0A
    MAD = 0x0B
    KNOCK = 0x0C
    JINGLE = 0x0D
    RINGING = 0x0E
    WHISPER_COLLISION = 0x1B

    # Short aliases for the waveforms whose feel maps cleanly to a UI role.
    TICK = 0x00
    CLICK = 0x02
    SOFT_CLICK = 0x04
    BUZZ = 0x06
    NOTIFICATION = 0x0E


WAVEFORMS: tuple[Waveform, ...] = tuple(
    sorted(set(Waveform.__members__.values()), key=lambda item: int(item))
)
WAVEFORM_NAMES: dict[int, str] = {
    int(member): name
    for name, member in Waveform.__members__.items()
    if name not in {"TICK", "CLICK", "SOFT_CLICK", "BUZZ", "NOTIFICATION"}
}

_ALIASES: dict[str, Waveform] = {
    "tick": Waveform.SHARP_STATE_CHANGE,
    "click": Waveform.SHARP_COLLISION,
    "soft_click": Waveform.SUBTLE_COLLISION,
    "buzz": Waveform.ANGRY_ALERT,
    "notification": Waveform.RINGING,
}


def parse_waveform(value: Waveform | int | str) -> Waveform:
    """Coerce a name, decimal, or hex value into a :class:`Waveform`."""
    if isinstance(value, Waveform):
        return value
    if isinstance(value, int):
        try:
            return Waveform(value)
        except ValueError:
            raise ValueError(
                f"unknown haptic waveform ID {value}; known: {waveform_list()}"
            ) from None
    token = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if token in _ALIASES:
        return _ALIASES[token]
    try:
        return Waveform[token.upper()]
    except KeyError:
        pass
    try:
        return Waveform(int(token, 0))
    except (ValueError, KeyError):
        raise ValueError(
            f"unknown haptic waveform {value!r}; known: {waveform_list()}"
        ) from None


def waveform_list() -> str:
    return ", ".join(
        f"{int(waveform):#04x} {WAVEFORM_NAMES[int(waveform)]}"
        for waveform in WAVEFORMS
    )


def waveform_name(value: Waveform | int) -> str:
    waveform_id = int(value)
    return WAVEFORM_NAMES.get(waveform_id, f"UNKNOWN_{waveform_id:#04x}")


@dataclass(frozen=True)
class HapticCapabilities:
    raw: bytes
    unknown_prefix: bytes
    waveform_mask: int

    @classmethod
    def from_payload(cls, payload: bytes) -> HapticCapabilities:
        raw = bytes(payload)
        prefix = raw[0:4].ljust(4, b"\x00")
        mask = int.from_bytes(raw[4:8].ljust(4, b"\x00"), "big") if len(raw) >= 5 else 0
        return cls(raw=raw, unknown_prefix=prefix, waveform_mask=mask)

    @property
    def advertised_ids(self) -> tuple[int, ...]:
        """Every waveform ID bit the firmware advertises, including unknowns."""
        return tuple(
            waveform_id
            for waveform_id in range(32)
            if self.waveform_mask & (1 << waveform_id)
        )

    @property
    def supported(self) -> tuple[Waveform, ...]:
        return tuple(w for w in WAVEFORMS if self.supports(w))

    def supports(self, waveform: Waveform | int) -> bool:
        waveform_id = int(waveform)
        if not 0 <= waveform_id <= 31:
            return False
        return bool(self.waveform_mask & (1 << waveform_id))


@dataclass(frozen=True)
class HapticConfig:
    flags: int
    intensity: int
    level_count: int
    level_step: int

    @property
    def enabled(self) -> bool:
        return bool(self.flags & FLAG_ENABLED)

    @property
    def power_save(self) -> bool:
        return bool(self.flags & FLAG_POWER_SAVE)

    @classmethod
    def from_payload(cls, payload: bytes) -> HapticConfig:
        if len(payload) < 3:
            raise UnsupportedResponse("haptic config reply is shorter than three bytes")
        flags, intensity, levels = payload[0], payload[1], payload[2]
        if intensity > 100:
            raise UnsupportedResponse(f"haptic intensity {intensity} is outside 0..100")
        return cls(
            flags=flags,
            intensity=intensity,
            level_count=levels & 0x0F,
            level_step=levels >> 4,
        )


@dataclass(frozen=True)
class HapticStatus:
    raw_status: int
    raw: bytes

    @property
    def ready(self) -> bool:
        return self.raw_status == 0


class HapticsFeature:
    """Typed access to the MX Master 4 haptic engine."""

    FEATURE_ID = FEATURE_ID

    def __init__(self, device: object) -> None:
        self._device = device

    def _call(self, function: int, params: bytes = b"") -> bytes:
        return bytes(self._device.call(FEATURE_ID, function, params).payload)  # type: ignore[attr-defined]

    def capabilities(self) -> HapticCapabilities:
        return HapticCapabilities.from_payload(self._call(0))

    def configuration(self) -> HapticConfig:
        return HapticConfig.from_payload(self._call(1))

    def set_configuration(
        self,
        *,
        enabled: bool | None = None,
        power_save: bool | None = None,
        intensity: int | None = None,
    ) -> HapticConfig:
        """Update selected config fields, preserving power-save and unknown bits."""
        current = self.configuration()
        if enabled is None and power_save is None and intensity is None:
            return current
        flags = current.flags
        if enabled is not None:
            flags = (flags | FLAG_ENABLED) if enabled else (flags & ~FLAG_ENABLED)
        if power_save is not None:
            flags = (
                (flags | FLAG_POWER_SAVE) if power_save else (flags & ~FLAG_POWER_SAVE)
            )
        new_intensity = current.intensity if intensity is None else int(intensity)
        if not 0 <= new_intensity <= 100:
            raise ValueError("haptic intensity must be within 0..100")
        reply = self._call(2, bytes([flags, new_intensity, 0]))
        # The reply describes what the firmware actually applied; it is not an echo.
        return HapticConfig.from_payload(reply)

    def set_intensity(self, intensity: int) -> HapticConfig:
        return self.set_configuration(intensity=intensity)

    def enable(self) -> HapticConfig:
        return self.set_configuration(enabled=True)

    def disable(self) -> HapticConfig:
        return self.set_configuration(enabled=False)

    def status(self) -> HapticStatus:
        payload = self._call(3)
        if not payload:
            raise UnsupportedResponse("empty haptic status reply")
        return HapticStatus(raw_status=payload[0], raw=payload)

    def play_id(self, waveform_id: int) -> None:
        """Play a raw waveform ID (0..255), for probing new firmware values."""
        if not 0 <= int(waveform_id) <= 0xFF:
            raise ValueError("waveform_id must be within 0..255")
        self._call(4, bytes([int(waveform_id)]))

    def play(
        self,
        waveform: Waveform | int | str,
        *,
        repeat: int = 1,
        delay: float = 0.35,
    ) -> Waveform:
        """Play a known waveform immediately, optionally repeating it."""
        parsed = parse_waveform(waveform)
        if repeat < 1:
            raise ValueError("repeat must be at least 1")
        for index in range(repeat):
            self._call(4, bytes([int(parsed)]))
            if index + 1 < repeat and delay > 0:
                time.sleep(delay)
        return parsed
