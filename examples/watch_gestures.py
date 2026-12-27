#!/usr/bin/env python3
"""Read gesture-button gestures directly from HID++ notifications."""

from __future__ import annotations

import argparse
import signal
import time

from mx4 import (
    MX4,
    ControlId,
    DivertedButtonsEvent,
    GestureRecognizer,
    RawMouseMoveEvent,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cid", type=lambda value: int(value, 0), default=int(ControlId.GESTURE)
    )
    parser.add_argument("--threshold", type=int, default=100)
    parser.add_argument(
        "--seconds", type=float, default=0.0, help="0 means until Ctrl+C"
    )
    args = parser.parse_args()

    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    with MX4.open() as mouse:
        cid = args.cid
        name = next(
            (item.name for item in mouse.controls.list_controls() if item.cid == cid),
            f"0x{cid:04x}",
        )
        before = mouse.controls.get_reporting(cid)
        recognizer = GestureRecognizer(threshold=args.threshold, names={cid: name})
        mouse.controls.divert(cid, enabled=True, raw_xy=True)
        print(f"watching {name} (0x{cid:04x}); Ctrl+C to stop")
        deadline = time.monotonic() + args.seconds if args.seconds > 0 else None
        pressed = False
        try:
            while not stopping and (deadline is None or time.monotonic() < deadline):
                timeout = 0.25
                if deadline is not None:
                    timeout = max(0.0, min(timeout, deadline - time.monotonic()))
                for report in mouse.device.read_notifications(timeout=timeout):
                    event = mouse.controls.decode_event(report)
                    if isinstance(event, DivertedButtonsEvent):
                        down = cid in event.cids
                        if down and not pressed:
                            recognizer.press(cid)
                        elif pressed and not down:
                            for gesture in recognizer.release(cid):
                                print(
                                    f"{gesture.key}: dx={gesture.dx} dy={gesture.dy} ({gesture.duration_ms:.0f} ms)"
                                )
                        pressed = down
                    elif isinstance(event, RawMouseMoveEvent) and pressed:
                        recognizer.move(cid, event.dx, event.dy)
        finally:
            mouse.controls.restore(before)
            print("restored reporting state")


if __name__ == "__main__":
    main()
