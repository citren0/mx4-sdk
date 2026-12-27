# SDK and API guide

Everything is importable from `mx4`; the runtime has no third-party dependencies. All HID++ calls are synchronous and must be used from one thread.

```python
from mx4 import MX4

with MX4.open() as mouse:          # auto-discovers hidraw node + device index
    print(mouse.path, mouse.device_index, mouse.device.software_id)
```

`MX4.open(path="auto", device_index=None, software_id=10, timeout=1.5)` scans Logitech hidraw nodes that declare HID++ report `0x11`, tries direct Bluetooth index `0xFF`, then receiver slots `1..6`, and returns the first HID++ device that exposes the haptic feature (`0x19B0`). Pin a node with `path="/dev/hidraw4"` and a slot with `device_index=3` if automatic discovery picks the wrong Logitech device.

Attributes on `MX4`:

| Attribute | Type | Purpose |
| --- | --- | --- |
| `device` | `HIDPPDevice` | raw requests, feature table, notification polling |
| `haptics` | `HapticsFeature` | `0x19B0` |
| `controls` | `ControlsFeature` | `0x1B04` |
| `force` | `ForceSensingFeature` | `0x19C0` |
| `device_information` | `DeviceInformationFeature` | `0x0003` identity/firmware |
| `device_name` | `DeviceNameFeature` | `0x0005` |
| `battery_feature` | `UnifiedBatteryFeature` | `0x1004` |

## Low-level HID++ device

```python
from mx4 import HIDPPDevice, open_device

with open_device("/dev/hidraw4", 1, required_feature=0x19B0) as device:
    print(device.protocol_version)            # (4, 5)
    entries = device.feature_table()          # list[FeatureEntry]
    reply = device.call(0x19B0, 0)            # Report
    print(reply.payload.hex(" "))
```

* `call(feature_id, function, params=b"", timeout=None, retries=1, long=None)` resolves the runtime feature index, builds the report, waits for the matching reply and decodes HID++ errors.
* Short reports are used when the payload fits three bytes, unless the transport declares only the long report (some direct Bluetooth links); then requests are widened automatically.
* Replies are matched on device index, feature index, function, and software ID. Notifications (software ID 0) that arrive while waiting are queued and returned by `read_notifications()`.
* `feature_table()` enumerates FeatureSet (`0x0001`); `feature_index(id)` and `feature_version(id)` are cached. Unknown feature → `FeatureNotSupported`.
* Errors: `RequestTimeout`, `FeatureCallError` (with `.code`, `.name`, `.feature_id`, `.function`), `ReceiverError`, `TransportError`, `PermissionDenied`, `DeviceDisconnected`, `ProtocolError`, `UnsupportedResponse`.

For a notification loop:

```python
while True:
    for report in mouse.device.read_notifications(timeout=0.25):
        event = mouse.controls.decode_event(report)
        if event is not None:
            ...
```

`read_notifications` only returns unsolicited reports (software ID 0). Do not call `device.call()` while another thread is using the same endpoint.

## Haptics (`0x19B0`)

```python
from mx4 import Waveform

config = mouse.haptics.configuration()
print(config.enabled, config.intensity, config.power_save, config.flags)

caps = mouse.haptics.capabilities()
print(caps.waveform_mask, caps.advertised_ids, caps.supported)
assert caps.supports(Waveform.HAPPY_ALERT)

mouse.haptics.play(Waveform.HAPPY_ALERT)          # or "happy_alert", "0x05"
mouse.haptics.play("knock", repeat=2, delay=0.4)
mouse.haptics.play_id(0x1F)                        # probe an unknown future ID

applied = mouse.haptics.set_configuration(enabled=True, intensity=75, power_save=False)
print(applied.intensity)                           # state reported by firmware, not an echo
mouse.haptics.set_intensity(60)
mouse.haptics.enable()
mouse.haptics.disable()
print(mouse.haptics.status().ready)
```

* `Waveform` has all 16 known IDs (`0x00..0x0E`, `0x1B`) with aliases `TICK`, `CLICK`, `SOFT_CLICK`, `BUZZ`, `NOTIFICATION`. `parse_waveform()` accepts names, case/space/hyphen variants, decimal, and hex.
* `set_configuration()` reads the current config first and preserves unnamed flag bits. With no change arguments it only reads.
* `set_configuration()` returns the state the device reports after the write. Firmware may round intensity or refuse a flag; trust the returned `HapticConfig`.
* Intensities outside `0..100` raise `ValueError` before any write. `play()` rejects unknown names before sending; `play_id()` exists for reverse-engineering unknown IDs.

## Reprog Controls V4 (`0x1B04`)

```python
from mx4 import ControlId, CidFlags, ControlReportingChange

table = mouse.controls.list_controls()
for info in table:
    print(f"0x{info.cid:04x}", info.name, info.flags,
          info.divertable, info.supports_raw_xy, info.supports_force_raw_xy)

cid = int(ControlId.SENSE_PANEL)          # 0x01A0
before = mouse.controls.get_reporting(cid)
print(before.diverted, before.raw_xy, before.remap, before.raw_wheel)

mouse.controls.set_reporting(
    cid,
    ControlReportingChange(diverted=True, raw_xy=True),
)
# Equivalent keyword form:
mouse.controls.divert(cid, enabled=True, raw_xy=True)   # returns readback ControlReporting
mouse.controls.restore(before)                          # writes the prior state back
```

* `ControlInfo` fields: `cid`, `task_id`, `flags` (`CidFlags`), `position`, `group`, `group_mask`; properties `divertable`, `supports_raw_xy`, `supports_force_raw_xy`, `supports_raw_wheel`.
* `ControlReporting`: `diverted`, `persistently_diverted`, `raw_xy`, `force_raw_xy`, `remap` (`int | None`), `analytics_key_events`, `raw_wheel`.
* `set_reporting(cid, change)` or `set_reporting(cid, diverted=True, raw_xy=True, ...)` returns `ControlReportingEcho`, where unchanged fields are `None`. A remap of `None` keeps the current remap (wire value 0); to clear a remap, remap the control to its own CID.
* `divert(cid, enabled=True, raw_xy=True)` sets temporary diversion; `divert(cid, enabled=False)` also clears raw XY unless `raw_xy` is passed explicitly. It returns `get_reporting(cid)` readback.
* `restore(reporting)` writes all previously read fields back and returns readback. Use it in a `finally` around any diagnostic diversion.
* `get_reporting` / `set_reporting` validate the echoed CID and raise `UnsupportedResponse` on a reply for another control. CIDs outside `0..0xFFFF` raise `ValueError`.
* `reset_all()` is only meaningful if `capabilities()["reset_all_cid_report_settings"]` is true.

### Decoding notifications

```python
from mx4 import DivertedButtonsEvent, RawMouseMoveEvent, RawWheelEvent

for report in mouse.device.read_notifications(timeout=0.25):
    event = mouse.controls.decode_event(report)
    if isinstance(event, DivertedButtonsEvent):
        print("down:", event.cids)             # complete snapshot, all zeros -> ()
    elif isinstance(event, RawMouseMoveEvent):
        print("raw:", event.dx, event.dy)      # signed, +x right, +y down
    elif isinstance(event, RawWheelEvent):
        print("wheel:", event.resolution, event.periods, event.delta_vertical)
```

`decode_event` returns `None` for replies carrying another client's software ID, broadcasts from another feature/device, and unknown functions. It also exposes analytics key events via `AnalyticsKeyEventsEvent`.

## Force Sensing Button (`0x19C0`)

```python
count = mouse.force.count()
button = mouse.force.info(0)
print(button.current, button.minimum, button.maximum, button.default, button.changeable)

actual = mouse.force.set_threshold(5200, 0)   # returns read-back value
print(actual)
```

`set_threshold()` reads metadata first, refuses read-only buttons with `ReadOnlyError`, refuses out-of-range values with `ValueError`, writes the big-endian threshold, then reads it back. One unit's public values are range 4071–6768, default 5089 — always read your own unit's range.

## Gestures

```python
from mx4 import GestureRecognizer, GestureStart, GestureDirectionChange, GestureEnd

recognizer = GestureRecognizer(threshold=100, hold_ms=450, hysteresis=1.2,
                               names={0x00C3: "gesture"})
recognizer.press(0x00C3, now=0.0)             # [GestureStart]
recognizer.move(0x00C3, 120, 0, now=0.05)     # [GestureDirectionChange(direction="right")]
recognizer.release(0x00C3, now=0.10)          # [GestureEnd(kind="swipe", key="swipe_right")]
```

`GestureEnd` fields: `control`, `name`, `kind` (`tap`/`hold`/`swipe`), `direction` (`left`/`right`/`up`/`down` or `None`), `dx`, `dy`, `duration_ms`, `key` (`tap`, `hold`, `swipe_left`, …), `angle_deg` (screen coordinates: 0 right, 90 down, -90 up). `hold` is only reported when no swipe threshold was crossed; swipes win over holds. A `hold_ms` of 0 disables holds.

`RadialSelector(slots, deadzone=80, start_angle_deg=-90)` maps a vector to a ring slot: slot 0 is at the top by default and indices advance clockwise. `selector.slot(dx, dy)` returns `None` inside the deadzone. `ring_slot(...)` is a convenience wrapper. The cursor freezes while raw XY is diverted, so the ring opens around the pointer and the thumb vector selects a slot.

If two raw-XY controls are held simultaneously, raw movement is routed to both; prefer holding one at a time.

## Actions and configuration

```python
from mx4 import parse_action, ActionRunner, VirtualKeyboard

for text in ("workspace_next", "keys:SUPER+PAGEUP", "cmd:notify-send hi", "none"):
    print(parse_action(text).describe())

with ActionRunner() as runner:                  # lazily creates /dev/uinput keyboard on first key action
    runner.run(parse_action("workspace_next"))
```

* `parse_action` returns an `Action(kind="none"|"keys"|"command", keys=..., command=..., source=...)`. Built-in names are in `mx4.actions.BUILTINS`; key names accept `KEY_*` or aliases such as `SUPER`, `CTRL`, `RETURN`, `PAGEUP`, and numeric codes.
* `VirtualKeyboard()` creates a uinput keyboard (EV_KEY + keybits 0..255) named "MX4 SDK virtual keyboard"; `combo(*codes, hold_ms=25)` presses, syncs, releases in reverse order, syncs. It works on Wayland and X11. Missing permission raises `UInputError` with a udev hint.
* `ActionRunner(dry_run=True)` logs instead of injecting/spawning. Injection adapters are injectable (`keyboard_factory`, `spawn`) for tests.

Config dataclasses in `mx4.config`: `Config`, `DeviceConfig`, `HapticsConfig`, `ForceConfig`, `ControlConfig`. `parse_config(text)` validates TOML and parses every binding action up front; `load_config(path=None)` uses `$XDG_CONFIG_HOME/mx4/config.toml` or defaults; `write_default_config()` writes the annotated stock file.

## Daemon internals

`mx4.daemon.Daemon` exposes the pieces used by the CLI and tests:

* `connect()` — open the mouse, apply haptics/force, save each control's original reporting, divert and verify readback. Returns `False` on errors and rolls back.
* `handle_event(event, now=None)` — feed a decoded controls event.
* `step(timeout=0.25)` — poll notifications and dispatch them.
* `shutdown()` — restore reporting, haptics, and force, then close (idempotent).
* `run_forever()` — reconnect loop + signal handling around the above.

Injected `opener(DeviceConfig) -> MX4`, `runner`, and `keyboard_factory` make the whole daemon testable without hardware.

## Testing without a mouse

`mx4.transport.MockTransport` accepts a `responder(report_bytes)` callback and records `written` reports:

```python
from mx4 import HIDPPDevice
from mx4.protocol import parse_report
from mx4.transport import MockTransport

def responder(data):
    request = parse_report(data)
    if (request.feature_index, request.function) == (0, 1):
        return bytes([0x10, request.device_index, 0, 0x1A, 4, 5, request.payload[2]])
    return None

with HIDPPDevice(MockTransport(responder), 0xFF) as device:
    assert device.ping(attempts=1)
```

The repository's tests use this plus a duck-typed feature device (`tests/helpers.py`) to exercise every payload layout, error path, gesture transition, daemon action, and CLI output without touching hardware.
