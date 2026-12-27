#!/usr/bin/env python3
"""Actions-Ring building block: turn the held Sense Panel into an 8-slot selector.

This is the protocol + recognition half of a ring UI. Print the selected slot
and tick the motor whenever the thumb crosses into a new sector; replace the
print with your overlay of choice (GTK layer shell, GNOME Shell extension, …).
"""

from __future__ import annotations

import argparse
import signal

from mx4 import (
    MX4,
    ControlId,
    DivertedButtonsEvent,
    RadialSelector,
    RawMouseMoveEvent,
    Waveform,
)

SLOTS = (
    "Overview",
    "Workspaces",
    "Terminal",
    "Screenshot",
    "Show desktop",
    "Minimize",
    "Media",
    "Lock",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slots", type=int, default=len(SLOTS))
    parser.add_argument("--deadzone", type=int, default=80)
    args = parser.parse_args()

    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    cid = int(ControlId.SENSE_PANEL)
    selector = RadialSelector(args.slots, deadzone=args.deadzone)
    with MX4.open() as mouse:
        before = mouse.controls.get_reporting(cid)
        mouse.controls.divert(cid, enabled=True, raw_xy=True)
        pressed = False
        dx = dy = 0
        slot: int | None = None
        print(f"hold the Sense Panel and slide; {args.slots} slots. Ctrl+C to stop")
        try:
            while not stopping:
                for report in mouse.device.read_notifications(timeout=0.25):
                    event = mouse.controls.decode_event(report)
                    if isinstance(event, DivertedButtonsEvent):
                        down = cid in event.cids
                        if down and not pressed:
                            pressed, dx, dy, slot = True, 0, 0, None
                            mouse.haptics.play(Waveform.SUBTLE_COLLISION)
                        elif pressed and not down:
                            pressed = False
                            if slot is None:
                                print("released without a selection (tap)")
                            else:
                                label = SLOTS[slot % len(SLOTS)]
                                print(f"selected slot {slot}: {label}")
                                mouse.haptics.play(Waveform.DAMP_STATE_CHANGE)
                    elif isinstance(event, RawMouseMoveEvent) and pressed:
                        dx += event.dx
                        dy += event.dy
                        new_slot = selector.slot(dx, dy)
                        if new_slot is not None and new_slot != slot:
                            slot = new_slot
                            print(f"slot {slot}")
                            mouse.haptics.play(Waveform.SUBTLE_COLLISION)
        finally:
            mouse.controls.restore(before)


if __name__ == "__main__":
    main()
