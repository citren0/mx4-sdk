"""Gesture recognition on top of diverted HID++ controls and raw XY events.

The firmware reports a held control's movement as signed ``dx``/``dy`` pairs
(positive X is right, positive Y is down). This module turns that stream into
tap, hold, and four-way swipe events, and provides a small radial selector for
building Actions Ring style interfaces.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class GestureStart:
    """A diverted control was pressed."""

    control: int
    name: str | None
    time: float


@dataclass(frozen=True)
class GestureDirectionChange:
    """The dominant swipe direction crossed the threshold or changed."""

    control: int
    name: str | None
    direction: str
    dx: int
    dy: int
    time: float


@dataclass(frozen=True)
class GestureEnd:
    """A diverted control was released; this is the recognized gesture."""

    control: int
    name: str | None
    kind: str
    direction: str | None
    dx: int
    dy: int
    duration_ms: float
    key: str
    angle_deg: float | None

    @property
    def is_tap(self) -> bool:
        return self.kind == "tap"

    @property
    def is_hold(self) -> bool:
        return self.kind == "hold"

    @property
    def is_swipe(self) -> bool:
        return self.kind == "swipe"


GestureSignal = GestureStart | GestureDirectionChange | GestureEnd


@dataclass
class _ActiveGesture:
    started_at: float
    dx: int = 0
    dy: int = 0
    direction: str | None = None


def angle_deg(dx: int, dy: int) -> float:
    """Return the vector angle in degrees: 0 right, 90 down, -90 up."""
    return math.degrees(math.atan2(dy, dx))


def _horizontal(dx: int) -> str:
    return "right" if dx >= 0 else "left"


def _vertical(dy: int) -> str:
    return "down" if dy >= 0 else "up"


class GestureRecognizer:
    """State machine for tap, hold, and swipe gestures on one or more controls.

    ``threshold`` is in raw sensor counts (100 counts is roughly 2.5 mm at
    1000 DPI according to mx4_linux's measurements; tune per surface and DPI).
    ``hysteresis`` makes a diagonal movement stick to its first axis until the
    other axis is clearly larger, avoiding jitter between adjacent directions.
    """

    def __init__(
        self,
        *,
        threshold: int = 100,
        hold_ms: int = 450,
        hysteresis: float = 1.2,
        names: dict[int, str] | None = None,
    ) -> None:
        if threshold < 1:
            raise ValueError("threshold must be at least 1 count")
        if hold_ms < 0:
            raise ValueError("hold_ms cannot be negative")
        if hysteresis < 1.0:
            raise ValueError("hysteresis must be at least 1.0")
        self.threshold = int(threshold)
        self.hold_ms = int(hold_ms)
        self.hysteresis = float(hysteresis)
        self.names = dict(names or {})
        self._active: dict[int, _ActiveGesture] = {}

    def _direction(self, dx: int, dy: int, current: str | None) -> str | None:
        ax, ay = abs(dx), abs(dy)
        if max(ax, ay) < self.threshold:
            return None
        if current is None:
            return _horizontal(dx) if ax >= ay else _vertical(dy)
        if current in ("left", "right"):
            if ay > ax * self.hysteresis:
                return _vertical(dy)
            return _horizontal(dx)
        if ax > ay * self.hysteresis:
            return _horizontal(dx)
        return _vertical(dy)

    def press(self, control: int, *, now: float | None = None) -> list[GestureSignal]:
        now = time.monotonic() if now is None else now
        if control in self._active:
            return []
        self._active[control] = _ActiveGesture(started_at=now)
        return [GestureStart(control=control, name=self.names.get(control), time=now)]

    def move(
        self,
        control: int,
        dx: int,
        dy: int,
        *,
        now: float | None = None,
    ) -> list[GestureSignal]:
        active = self._active.get(control)
        if active is None:
            return []
        now = time.monotonic() if now is None else now
        active.dx += int(dx)
        active.dy += int(dy)
        direction = self._direction(active.dx, active.dy, active.direction)
        if direction == active.direction or direction is None:
            return []
        active.direction = direction
        return [
            GestureDirectionChange(
                control=control,
                name=self.names.get(control),
                direction=direction,
                dx=active.dx,
                dy=active.dy,
                time=now,
            )
        ]

    def release(self, control: int, *, now: float | None = None) -> list[GestureSignal]:
        active = self._active.pop(control, None)
        if active is None:
            return []
        now = time.monotonic() if now is None else now
        duration_ms = max(0.0, (now - active.started_at) * 1000.0)
        # Re-evaluate on release: a quick flick can cross the threshold in the
        # very last raw-XY report that arrived before the button-up event.
        direction = (
            self._direction(active.dx, active.dy, active.direction) or active.direction
        )
        if direction is not None:
            kind = "swipe"
            key = f"swipe_{direction}"
            vector_angle: float | None = angle_deg(active.dx, active.dy)
        elif self.hold_ms > 0 and duration_ms >= self.hold_ms:
            kind = "hold"
            direction = None
            key = "hold"
            vector_angle = None
        else:
            kind = "tap"
            direction = None
            key = "tap"
            vector_angle = None
        return [
            GestureEnd(
                control=control,
                name=self.names.get(control),
                kind=kind,
                direction=direction,
                dx=active.dx,
                dy=active.dy,
                duration_ms=duration_ms,
                key=key,
                angle_deg=vector_angle,
            )
        ]

    def cancel(self, control: int | None = None) -> None:
        if control is None:
            self._active.clear()
        else:
            self._active.pop(control, None)

    def is_pressed(self, control: int) -> bool:
        return control in self._active

    @property
    def active_controls(self) -> tuple[int, ...]:
        return tuple(self._active)


class RadialSelector:
    """Map an XY vector to a slot on an Actions Ring style radial menu.

    Slot 0 is at ``start_angle_deg`` (default: straight up, -90 degrees) and
    slots advance clockwise. A vector shorter than ``deadzone`` selects nothing.
    """

    def __init__(
        self,
        slots: int,
        *,
        deadzone: int = 80,
        start_angle_deg: float = -90.0,
    ) -> None:
        if slots < 1:
            raise ValueError("slots must be at least 1")
        if deadzone < 0:
            raise ValueError("deadzone cannot be negative")
        self.slots = int(slots)
        self.deadzone = int(deadzone)
        self.start_angle_deg = float(start_angle_deg)

    def slot(self, dx: int, dy: int) -> int | None:
        if max(abs(dx), abs(dy)) < self.deadzone:
            return None
        if self.slots == 1:
            return 0
        offset = (angle_deg(dx, dy) - self.start_angle_deg) % 360.0
        step = 360.0 / self.slots
        return int(((offset + step / 2.0) % 360.0) // step) % self.slots


def ring_slot(
    dx: int,
    dy: int,
    slots: int,
    *,
    deadzone: int = 80,
    start_angle_deg: float = -90.0,
) -> int | None:
    """Convenience wrapper around :class:`RadialSelector`."""
    return RadialSelector(
        slots, deadzone=deadzone, start_angle_deg=start_angle_deg
    ).slot(dx, dy)
