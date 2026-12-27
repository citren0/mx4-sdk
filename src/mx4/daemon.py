"""Gesture + haptic daemon for GNOME on Wayland or X11.

The daemon owns one HID++ connection, temporarily diverts the configured
controls, consumes their raw XY notifications, runs a per-control gesture
recognizer, plays haptic feedback, and injects desktop actions through
/dev/uinput or a shell command. On clean shutdown it restores the reporting
state and haptic configuration it found.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from collections.abc import Callable

from .actions import Action, ActionRunner, VirtualKeyboard
from .config import Config, ConfigError, ControlConfig, DeviceConfig, load_config
from .errors import MX4Error, UInputError
from .features.controls import (
    DivertedButtonsEvent,
    RawMouseMoveEvent,
    RawWheelEvent,
    control_name,
)
from .gestures import (
    GestureDirectionChange,
    GestureEnd,
    GestureRecognizer,
    GestureSignal,
    GestureStart,
)
from .mouse import MX4

logger = logging.getLogger("mx4.daemon")

DEFAULT_EVENT_TIMEOUT = 0.25
RECONNECT_DELAY = 2.0
CONNECT_LOG_INTERVAL = 30.0


def default_opener(device: DeviceConfig) -> MX4:
    return MX4.open(
        path=device.path,
        device_index=device.index,
        software_id=device.software_id,
    )


class Daemon:
    """Event loop and action dispatcher. Call :meth:`run_forever` or drive with :meth:`connect` / :meth:`step`."""

    def __init__(
        self,
        config: Config,
        *,
        dry_run: bool = False,
        opener: Callable[[DeviceConfig], MX4] | None = None,
        runner: ActionRunner | None = None,
        keyboard_factory: Callable[[], VirtualKeyboard] | None = None,
    ) -> None:
        self.config = config
        self.dry_run = dry_run
        self.mouse: MX4 | None = None
        self._opener = opener or default_opener
        self._owns_runner = runner is None
        if runner is None:
            runner = ActionRunner(dry_run=dry_run, keyboard_factory=keyboard_factory)
        self._runner = runner
        self._controls: dict[int, ControlConfig] = {
            control.cid: control for control in config.controls if control.enabled
        }
        self._recognizers: dict[int, GestureRecognizer] = {
            cid: GestureRecognizer(
                threshold=control.threshold,
                hold_ms=control.hold_ms,
                names={cid: control.name},
            )
            for cid, control in self._controls.items()
        }
        self._actions: dict[tuple[int, str], Action] = {}
        self._active: dict[int, ControlConfig] = {}
        self._effective_raw_xy: dict[int, bool] = {}
        self._saved_reporting: dict[int, object] = {}
        self._original_haptic: object | None = None
        self._original_force: int | None = None
        self._pressed: set[int] = set()
        self._last_play = float("-inf")
        self._last_connect_log = float("-inf")
        self._stop = False

    # -- setup -------------------------------------------------------------

    def _prepare_actions(self) -> None:
        self._actions.clear()
        for control in self._controls.values():
            for key, value in control.bindings.items():
                try:
                    self._actions[(control.cid, key)] = _parse_action(value)
                except MX4Error as exc:
                    logger.error("invalid action for %s.%s: %s", control.name, key, exc)
                    raise

    def connect(self) -> bool:
        """Open the mouse and apply configuration; returns True on success."""
        if self.mouse is not None:
            return True
        self._prepare_actions()
        try:
            mouse = self._opener(self.config.device)
        except (MX4Error, OSError) as exc:
            now = time.monotonic()
            if now - self._last_connect_log >= CONNECT_LOG_INTERVAL:
                self._last_connect_log = now
                logger.warning("mouse not available: %s (will keep retrying)", exc)
            return False
        self.mouse = mouse
        logger.info(
            "connected to %s at %s (device index %#04x)",
            mouse.name(),
            mouse.path,
            mouse.device_index,
        )
        try:
            self._apply_settings()
        except (MX4Error, OSError) as exc:
            logger.error("could not apply daemon settings: %s", exc)
            self._disconnect(restore=True)
            return False
        return True

    def _apply_settings(self) -> None:
        mouse = self.mouse
        if mouse is None:
            raise RuntimeError("connect() must succeed before applying settings")
        cfg = self.config
        self._active.clear()
        self._effective_raw_xy.clear()
        self._saved_reporting.clear()
        self._pressed.clear()
        for recognizer in self._recognizers.values():
            recognizer.cancel()

        # 1. Haptics first so later interactions can use it.
        current = mouse.haptics.configuration()
        self._original_haptic = current
        target_changed = (
            current.enabled != cfg.haptics.enabled
            or current.power_save != cfg.haptics.power_save
            or current.intensity != cfg.haptics.level
        )
        if target_changed:
            applied = mouse.haptics.set_configuration(
                enabled=cfg.haptics.enabled,
                power_save=cfg.haptics.power_save,
                intensity=cfg.haptics.level,
            )
            logger.info(
                "haptics: enabled=%s power_save=%s level=%d",
                applied.enabled,
                applied.power_save,
                applied.intensity,
            )
        else:
            logger.info(
                "haptics already at enabled=%s power_save=%s level=%d",
                current.enabled,
                current.power_save,
                current.intensity,
            )

        # 2. Optional Sense Panel force threshold.
        if cfg.force.threshold > 0:
            try:
                original_force = mouse.force.get_threshold(0)
                actual = mouse.force.set_threshold(cfg.force.threshold, 0)
                self._original_force = original_force
                logger.info("force threshold: %d -> %d", original_force, actual)
            except (MX4Error, ValueError, OSError) as exc:
                logger.warning("force threshold not applied: %s", exc)

        # 3. Controls: read capabilities and original state before diverting.
        try:
            table = {info.cid: info for info in mouse.controls.list_controls()}
        except (MX4Error, OSError) as exc:
            logger.warning("could not read control table: %s", exc)
            table = {}
        for cid, control in self._controls.items():
            info = table.get(cid)
            if info is None:
                logger.warning(
                    "control %s (%#06x) is not in the device table; skipped",
                    control.name,
                    cid,
                )
                continue
            if not info.divertable:
                logger.warning(
                    "control %s (%#06x) is not divertable; skipped", control.name, cid
                )
                continue
            effective_raw_xy = bool(control.raw_xy and info.supports_raw_xy)
            if control.raw_xy and not effective_raw_xy:
                logger.warning(
                    "control %s (%#06x) does not advertise raw XY; swipe gestures disabled for it",
                    control.name,
                    cid,
                )
            try:
                original = mouse.controls.get_reporting(cid)
                self._saved_reporting[cid] = original
                readback = mouse.controls.divert(
                    cid, enabled=True, raw_xy=effective_raw_xy
                )
            except (MX4Error, OSError) as exc:
                logger.error("could not divert %s (%#06x): %s", control.name, cid, exc)
                continue
            if not readback.diverted or (effective_raw_xy and not readback.raw_xy):
                logger.error(
                    "control %s (%#06x) did not report the requested diversion (diverted=%s raw_xy=%s)",
                    control.name,
                    cid,
                    readback.diverted,
                    readback.raw_xy,
                )
                continue
            self._active[cid] = control
            self._effective_raw_xy[cid] = effective_raw_xy
            logger.info(
                "control %s (%#06x): diverted, raw_xy=%s",
                control.name,
                cid,
                effective_raw_xy,
            )

    def _disconnect(self, *, restore: bool) -> None:
        mouse, self.mouse = self.mouse, None
        if mouse is None:
            return
        if restore:
            for cid, reporting in list(self._saved_reporting.items()):
                try:
                    mouse.controls.restore(reporting)  # type: ignore[arg-type]
                    logger.info(
                        "restored reporting for %s (%#06x)", control_name(cid), cid
                    )
                except (MX4Error, OSError) as exc:
                    logger.debug("could not restore reporting for %#06x: %s", cid, exc)
            original_haptic = self._original_haptic
            if original_haptic is not None:
                try:
                    mouse.haptics.set_configuration(
                        enabled=original_haptic.enabled,  # type: ignore[attr-defined]
                        power_save=original_haptic.power_save,  # type: ignore[attr-defined]
                        intensity=original_haptic.intensity,  # type: ignore[attr-defined]
                    )
                    logger.info("restored previous haptic configuration")
                except (MX4Error, OSError) as exc:
                    logger.debug("could not restore haptic configuration: %s", exc)
            if self._original_force is not None:
                try:
                    mouse.force.set_threshold(self._original_force, 0)
                    logger.info("restored force threshold %d", self._original_force)
                except (MX4Error, ValueError, OSError) as exc:
                    logger.debug("could not restore force threshold: %s", exc)
        try:
            mouse.close()
        except (MX4Error, OSError) as exc:
            logger.debug("error while closing mouse: %s", exc)
        self._active.clear()
        self._effective_raw_xy.clear()
        self._saved_reporting.clear()
        self._pressed.clear()
        self._original_haptic = None
        self._original_force = None
        for recognizer in self._recognizers.values():
            recognizer.cancel()

    # -- input handling ----------------------------------------------------

    def step(self, timeout: float = DEFAULT_EVENT_TIMEOUT) -> bool:
        """Process one batch of HID++ notifications. Returns True if any arrived."""
        mouse = self.mouse
        if mouse is None:
            return False
        reports = mouse.device.read_notifications(timeout=timeout)
        if not reports:
            return False
        now = time.monotonic()
        for report in reports:
            event = mouse.controls.decode_event(report)
            if event is not None:
                self.handle_event(event, now=now)
        return True

    def handle_event(self, event: object, *, now: float | None = None) -> None:
        """Handle one decoded controls event (also usable directly in tests)."""
        now = time.monotonic() if now is None else now
        if isinstance(event, DivertedButtonsEvent):
            our_down = {cid for cid in event.cids if cid in self._active}
            for cid in sorted(our_down - self._pressed):
                self._on_press(cid, now)
            for cid in sorted(self._pressed - our_down):
                self._on_release(cid, now)
            self._pressed = our_down
        elif isinstance(event, RawMouseMoveEvent):
            for cid in sorted(self._pressed):
                if not self._effective_raw_xy.get(cid):
                    continue
                recognizer = self._recognizers[cid]
                for signal_ in recognizer.move(cid, event.dx, event.dy, now=now):
                    self._on_signal(cid, signal_)
        elif isinstance(event, RawWheelEvent):
            # Wheel diversion is not used by this daemon.
            return

    def _on_press(self, cid: int, now: float) -> None:
        for signal_ in self._recognizers[cid].press(cid, now=now):
            self._on_signal(cid, signal_)

    def _on_release(self, cid: int, now: float) -> None:
        for signal_ in self._recognizers[cid].release(cid, now=now):
            self._on_signal(cid, signal_)

    def _on_signal(self, cid: int, signal_: GestureSignal) -> None:
        control = self._active[cid]
        if isinstance(signal_, GestureStart):
            logger.debug("%s pressed", control.name)
            self._play_configured(self.config.haptics.on_press)
        elif isinstance(signal_, GestureDirectionChange):
            logger.debug(
                "%s moving %s (dx=%d dy=%d)",
                control.name,
                signal_.direction,
                signal_.dx,
                signal_.dy,
            )
            self._play_configured(self.config.haptics.on_tick)
        elif isinstance(signal_, GestureEnd):
            self._on_gesture_end(control, signal_)

    def _on_gesture_end(self, control: ControlConfig, signal_: GestureEnd) -> None:
        action = self._actions.get((control.cid, signal_.key), Action(kind="none"))
        logger.info(
            "%s: %s (dx=%d dy=%d, %.0f ms)%s",
            control.name,
            signal_.key,
            signal_.dx,
            signal_.dy,
            signal_.duration_ms,
            f" -> {action.describe()}" if not action.is_empty else " (unbound)",
        )
        if action.is_empty:
            return
        # Confirmation feedback is not rate-limited away by the press pulse.
        self._play_configured(self.config.haptics.on_gesture, force=True)
        try:
            self._runner.run(action)
        except (MX4Error, UInputError, OSError) as exc:
            logger.error("action %s failed: %s", action.describe(), exc)

    def _play_configured(self, waveform: str | None, *, force: bool = False) -> None:
        mouse = self.mouse
        if mouse is None or not self.config.haptics.enabled or not waveform:
            return
        now = time.monotonic()
        min_interval = self.config.haptics.min_interval_ms
        if not force and (now - self._last_play) * 1000.0 < min_interval:
            return
        self._last_play = now
        try:
            mouse.haptics.play(waveform)
        except (MX4Error, OSError, ValueError) as exc:
            logger.debug("haptic play %r failed: %s", waveform, exc)

    # -- main loop ---------------------------------------------------------

    def stop(self) -> None:
        self._stop = True

    def shutdown(self) -> None:
        """Restore the mouse's prior state and close resources (safe to call twice)."""
        self._disconnect(restore=True)
        if self._owns_runner:
            self._runner.close()

    def _sleep(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while not self._stop and time.monotonic() < deadline:
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

    def run_forever(self) -> None:
        self._stop = False
        previous_handlers: dict[int, object] = {}
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, lambda _signum, _frame: self.stop())
        logger.info("daemon starting (dry-run=%s)", self.dry_run)
        try:
            while not self._stop:
                if self.mouse is None and not self.connect():
                    self._sleep(RECONNECT_DELAY)
                    continue
                try:
                    self.step()
                except (MX4Error, OSError) as exc:
                    logger.warning("device error: %s — reconnecting", exc)
                    self._disconnect(restore=False)
                    self._sleep(RECONNECT_DELAY)
        finally:
            self.shutdown()
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)
            logger.info("daemon stopped")


def _parse_action(value: str) -> Action:
    from .actions import parse_action

    return parse_action(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mx4d",
        description="Run MX Master 4 gestures and haptic feedback as a daemon.",
    )
    parser.add_argument(
        "--config", help="config file (default: ~/.config/mx4/config.toml)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="log actions instead of injecting them"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"mx4d: {exc}", file=sys.stderr)
        return 2
    daemon = Daemon(config, dry_run=args.dry_run)
    try:
        daemon.run_forever()
    except KeyboardInterrupt:
        daemon.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
