from __future__ import annotations

import pytest

from mx4.gestures import (
    GestureDirectionChange,
    GestureEnd,
    GestureRecognizer,
    GestureStart,
    RadialSelector,
    angle_deg,
    ring_slot,
)


def test_press_and_release_without_movement_is_a_tap():
    recognizer = GestureRecognizer(threshold=100, hold_ms=450, names={0xC3: "gesture"})
    started = recognizer.press(0xC3, now=10.0)
    assert len(started) == 1 and isinstance(started[0], GestureStart)
    assert started[0].name == "gesture"
    ended = recognizer.release(0xC3, now=10.1)
    assert len(ended) == 1 and isinstance(ended[0], GestureEnd)
    gesture = ended[0]
    assert gesture.kind == "tap" and gesture.key == "tap"
    assert gesture.direction is None
    assert gesture.angle_deg is None
    assert gesture.dx == 0 and gesture.dy == 0
    assert gesture.duration_ms == pytest.approx(100.0)
    assert gesture.is_tap and not gesture.is_hold and not gesture.is_swipe


def test_sub_threshold_movement_is_still_a_tap():
    recognizer = GestureRecognizer(threshold=100)
    recognizer.press(1, now=0)
    assert recognizer.move(1, 40, -30, now=0.1) == []
    gesture = recognizer.release(1, now=0.2)[0]
    assert gesture.kind == "tap"
    assert (gesture.dx, gesture.dy) == (40, -30)


@pytest.mark.parametrize(
    ("dx", "dy", "direction", "key", "angle"),
    [
        (200, 0, "right", "swipe_right", 0.0),
        (-200, 0, "left", "swipe_left", 180.0),
        (0, 200, "down", "swipe_down", 90.0),
        (0, -200, "up", "swipe_up", -90.0),
    ],
)
def test_four_way_swipes(dx, dy, direction, key, angle):
    recognizer = GestureRecognizer(threshold=100)
    recognizer.press(7, now=0)
    changes = recognizer.move(7, dx, dy, now=0.1)
    assert len(changes) == 1 and isinstance(changes[0], GestureDirectionChange)
    assert changes[0].direction == direction
    gesture = recognizer.release(7, now=0.2)[0]
    assert gesture.kind == "swipe" and gesture.key == key
    assert gesture.direction == direction
    assert gesture.dx == dx and gesture.dy == dy
    assert gesture.angle_deg == pytest.approx(angle)
    assert gesture.is_swipe


def test_direction_is_emitted_once_when_crossing_the_threshold():
    recognizer = GestureRecognizer(threshold=100)
    recognizer.press(7, now=0)
    assert recognizer.move(7, 50, 0, now=0.01) == []
    changes = recognizer.move(7, 60, 0, now=0.02)
    assert len(changes) == 1 and changes[0].dx == 110
    # More movement in the same direction does not re-emit a tick.
    assert recognizer.move(7, 30, 0, now=0.03) == []


def test_tie_prefers_horizontal_and_diagonal_uses_hysteresis():
    recognizer = GestureRecognizer(threshold=100, hysteresis=2.0)
    recognizer.press(1, now=0)
    changes = recognizer.move(1, 100, 100, now=0.01)
    assert changes and changes[0].direction == "right"

    # 140,140 is still within the horizontal hysteresis band (140 <= 140*2).
    assert recognizer.move(1, 40, 40, now=0.02) == []
    # 140,290 crosses it decisively.
    changes = recognizer.move(1, 0, 150, now=0.03)
    assert len(changes) == 1 and changes[0].direction == "down"
    assert recognizer.release(1, now=0.04)[0].key == "swipe_down"


def test_horizontal_sign_can_flip_without_switching_axis():
    recognizer = GestureRecognizer(threshold=100, hysteresis=2.0)
    recognizer.press(1, now=0)
    assert recognizer.move(1, 120, 0, now=0.01)[0].direction == "right"
    changes = recognizer.move(1, -260, 0, now=0.02)
    assert len(changes) == 1 and changes[0].direction == "left"
    assert changes[0].dx == -140


def test_hold_requires_no_swipe_and_enough_time():
    recognizer = GestureRecognizer(threshold=100, hold_ms=450)
    recognizer.press(1, now=0)
    assert recognizer.release(1, now=0.449)[0].key == "tap"
    recognizer.press(1, now=0)
    gesture = recognizer.release(1, now=0.450)[0]
    assert gesture.kind == "hold" and gesture.key == "hold"
    assert gesture.duration_ms == pytest.approx(450.0)
    assert gesture.is_hold


def test_swipe_wins_over_hold_when_both_apply():
    recognizer = GestureRecognizer(threshold=100, hold_ms=100)
    recognizer.press(1, now=0)
    recognizer.move(1, 0, -150, now=0.2)
    gesture = recognizer.release(1, now=5.0)[0]
    assert gesture.kind == "swipe" and gesture.key == "swipe_up"


def test_hold_ms_zero_disables_holds():
    recognizer = GestureRecognizer(threshold=100, hold_ms=0)
    recognizer.press(1, now=0)
    assert recognizer.release(1, now=10)[0].key == "tap"


def test_multiple_controls_are_tracked_independently():
    recognizer = GestureRecognizer(threshold=100, names={1: "one", 2: "two"})
    recognizer.press(1, now=0)
    recognizer.press(2, now=0)
    assert set(recognizer.active_controls) == {1, 2}
    recognizer.move(1, 150, 0, now=0.1)
    assert recognizer.release(2, now=0.2)[0].key == "tap"
    assert recognizer.release(1, now=0.3)[0].key == "swipe_right"
    assert recognizer.active_controls == ()


def test_duplicate_press_and_unknown_release_are_ignored():
    recognizer = GestureRecognizer()
    assert len(recognizer.press(1, now=0)) == 1
    assert recognizer.press(1, now=0.1) == []
    assert recognizer.release(99, now=0.2) == []
    assert recognizer.move(99, 200, 0, now=0.2) == []
    assert recognizer.is_pressed(1)


def test_cancel_removes_active_state():
    recognizer = GestureRecognizer()
    recognizer.press(1, now=0)
    recognizer.cancel(1)
    assert not recognizer.is_pressed(1)
    assert recognizer.release(1, now=1) == []
    recognizer.press(1, now=0)
    recognizer.press(2, now=0)
    recognizer.cancel()
    assert recognizer.active_controls == ()


def test_release_rechecks_a_last_moment_crossing():
    recognizer = GestureRecognizer(threshold=100)
    recognizer.press(1, now=0)
    recognizer.move(1, 99, 0, now=0.01)  # no event yet
    # A 1-count event delivered via a callback-less move still updates state.
    assert recognizer.move(1, 1, 0, now=0.02)[0].direction == "right"
    assert recognizer.release(1, now=0.03)[0].key == "swipe_right"


def test_invalid_recognizer_settings_are_rejected():
    with pytest.raises(ValueError):
        GestureRecognizer(threshold=0)
    with pytest.raises(ValueError):
        GestureRecognizer(hold_ms=-1)
    with pytest.raises(ValueError):
        GestureRecognizer(hysteresis=0.5)


def test_angle_convention():
    assert angle_deg(1, 0) == 0.0
    assert angle_deg(0, 1) == 90.0
    assert angle_deg(-1, 0) == 180.0
    assert angle_deg(0, -1) == -90.0


@pytest.mark.parametrize(
    ("dx", "dy", "slot"),
    [
        (0, -100, 0),
        (100, -100, 1),
        (100, 0, 2),
        (100, 100, 3),
        (0, 100, 4),
        (-100, 100, 5),
        (-100, 0, 6),
        (-100, -100, 7),
    ],
)
def test_radial_selector_eight_slots_start_at_top(dx, dy, slot):
    assert RadialSelector(8, deadzone=80).slot(dx, dy) == slot
    assert ring_slot(dx, dy, 8, deadzone=80) == slot


def test_radial_selector_deadzone_single_slot_and_custom_start():
    selector = RadialSelector(4, deadzone=80)
    assert selector.slot(50, -50) is None
    assert selector.slot(80, 0) == 1
    assert RadialSelector(1, deadzone=10).slot(0, -20) == 0
    assert RadialSelector(1, deadzone=10).slot(0, -5) is None
    right_start = RadialSelector(4, deadzone=0, start_angle_deg=0)
    assert right_start.slot(100, 0) == 0
    assert right_start.slot(0, 100) == 1
    assert right_start.slot(-100, 0) == 2
    assert right_start.slot(0, -100) == 3


def test_radial_selector_rejects_invalid_arguments():
    with pytest.raises(ValueError):
        RadialSelector(0)
    with pytest.raises(ValueError):
        RadialSelector(4, deadzone=-1)
