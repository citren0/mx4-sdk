# mx4-sdk

[![CI](https://github.com/citren0/mx4-sdk/actions/workflows/ci.yml/badge.svg)](https://github.com/citren0/mx4-sdk/actions/workflows/ci.yml)

**Unofficial Python SDK and Linux daemon for the Logitech MX Master 4's haptics, gesture button, and force-sensing Sense Panel.**

It talks HID++ 2.0 straight to the mouse over `/dev/hidraw` — no Logi Options+, no account, no telemetry, and no third-party runtime dependencies. First-class target: **Gentoo + GNOME on Wayland or X11** (the daemon also works on X11 desktops generally because it injects keys through `/dev/uinput`).

> **Hardware status:** The protocol model is assembled from public reverse-engineering and cross-checked across Solaar, OpenLogi, logi-tune-linux, mx4_linux, and logiops issue #520. The host-side code is covered by unit tests against a simulated HID++ device. This repository was built in a remote session without the mouse attached, so **the first physical bring-up is still yours**: `mx4 doctor` and `mx4 probe` are included to validate your unit in one command.

## What works

| Area | What the SDK does | HID++ feature |
| --- | --- | --- |
| Haptics | All 16 firmware waveforms, intensity 0–100, enable/disable, power-save flag, engine status | `0x19B0` |
| Gestures | Divert the gesture button and Sense Panel, capture raw XY while held, recognize tap / hold / 4-way swipe | `0x1B04` |
| Sense Panel | Read and tune the press force threshold, with read-back verification | `0x19C0` |
| Actions Ring | `RadialSelector` turns held-thumb movement into ring slots; haptic ticks on direction changes | `0x1B04` + `0x19B0` |
| Controls | Enumerate the device's control table and reporting state; temporarily divert and cleanly restore | `0x1B04` |
| Identity | Name, model ID, firmware entities, battery state | `0x0003`, `0x0005`, `0x1004` |
| Desktop daemon | Default GNOME bindings (workspaces, overview, app grid, show desktop, minimize), configurable via TOML, uinput key injection, shell commands | — |
| Diagnostics | Feature table dump, full protocol probe (JSON), live gesture watcher, environment doctor | — |

## Quick start (Gentoo + GNOME)

```bash
git clone https://github.com/citren0/mx4-sdk.git
cd mx4-sdk
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"        # runtime has zero dependencies; [dev] adds pytest

# Allow your logged-in user to read/write the mouse's hidraw node and /dev/uinput.
sudo install -m 0644 packaging/udev/99-mx4.rules /etc/udev/rules.d/99-mx4.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
# Re-plug the Bolt receiver, or disconnect/reconnect the mouse's Bluetooth link.

mx4 doctor                      # permissions, uinput, hidraw discovery, HID++ ping
mx4 status                      # battery, haptics, force threshold, control table
mx4 haptic play happy_alert     # the mouse should buzz
mx4 watch                       # press the gesture button / Sense Panel and flick
```

`mx4 doctor` exiting non-zero tells you exactly which permission or device check failed. A typical healthy run looks like:

```
[ok] python         3.13.5
[ok] uinput         /dev/uinput writable
[ok] hidpp nodes    /dev/hidraw4 (Logitech Bolt Receiver)
[ok] udev rule      /etc/udev/rules.d/99-mx4.rules
[ok] mx master 4    MX Master 4 at /dev/hidraw4 index 0x01
```

### If `doctor` says permission denied

The udev rule uses `TAG+="uaccess"`, which is handled by a logind-compatible seat manager: **systemd-logind** or **elogind** (the usual Gentoo OpenRC + elogind setup). It attaches an ACL for your active seat session, so it normally works on both. Verify with `getfacl /dev/hidrawN /dev/uinput`; if your user appears with `rw-`, you are done. If no ACL is applied (for example OpenRC without elogind, a udev build without uaccess/ACL support, or an older eudev setup), use the group-permission fallback in [docs/gentoo-gnome.md](docs/gentoo-gnome.md).

## Run gestures + haptic feedback as a daemon

```bash
mx4 config init                 # writes ~/.config/mx4/config.toml
$EDITOR ~/.config/mx4/config.toml
mx4 daemon                      # foreground; Ctrl+C restores the mouse's prior state
```

Default bindings out of the box:

| Control | Tap | Swipe left / right | Swipe up | Swipe down |
| --- | --- | --- | --- | --- |
| Gesture button (`0x00c3`) | App grid (`Super+A`) | Workspace prev / next (`Super+PgUp/PgDn`) | Show desktop (`Super+D`) | Minimize (`Super+H`) |
| Sense Panel (`0x01a0`) | Overview (`Super`) | Workspace prev / next | Show desktop | Minimize |

Every touch of a configured control gives a subtle press pulse, every recognized action gives a confirmation pulse (`damp_state_change`), and the daemon restores the mouse's original diversion and haptic settings when it exits cleanly.

Install it as a user service on systemd:

```bash
./scripts/install-systemd-user.sh
systemctl --user enable --now mx4d
journalctl --user -u mx4d -f
```

On OpenRC + elogind (or any session without user systemd), use the Desktop Entry in `packaging/autostart/` and adjust its `Exec=` to the absolute path of your `mx4` executable; see [docs/gentoo-gnome.md](docs/gentoo-gnome.md).

### Configuration

The full annotated default is printed by `mx4 config default`. Shape:

```toml
[device]
path = "auto"          # or pin "/dev/hidraw4"
index = "auto"         # 255 = direct Bluetooth, 1..6 = receiver slot; or "auto"
software_id = 10       # HID++ software-ID nibble, 1..15

[haptics]
enabled = true
level = 60
power_save = false
on_press = "subtle_collision"
on_gesture = "damp_state_change"
on_tick = ""           # optional waveform while sliding across regions
min_interval_ms = 120

[force]
threshold = 0          # 0 leaves the firmware value alone

[[controls]]
name = "gesture_button"
cid = 0x00c3
raw_xy = true
threshold = 100        # swipe threshold in sensor counts
hold_ms = 450
bindings = { tap = "app_grid", swipe_left = "workspace_prev", swipe_right = "workspace_next",
             swipe_up = "show_desktop", swipe_down = "minimize", hold = "none" }
```

Binding values can be:

* a built-in name from `mx4 actions` (`workspace_next`, `overview`, `show_desktop`, …),
* `keys:KEY_LEFTMETA KEY_PAGEDOWN` (or `keys:SUPER+PAGEDOWN`),
* `cmd:notify-send "hello from the mouse"`,
* `none` or `""`.

## SDK in 30 seconds

```python
from mx4 import MX4, Waveform

with MX4.open() as mouse:
    print(mouse.name(), mouse.battery())
    mouse.haptics.play(Waveform.HAPPY_ALERT)
    mouse.haptics.set_intensity(80)
    mouse.force.set_threshold(5200)

    for control in mouse.controls.list_controls():
        print(f"0x{control.cid:04x}", control.name,
              "divertable" if control.divertable else "",
              "raw-xy" if control.supports_raw_xy else "")
```

Listening for gestures at the protocol level:

```python
from mx4 import MX4, ControlId, GestureRecognizer, DivertedButtonsEvent, RawMouseMoveEvent

with MX4.open() as mouse:
    cid = int(ControlId.GESTURE)
    recognizer = GestureRecognizer(threshold=100, hold_ms=500, names={cid: "gesture"})
    before = mouse.controls.get_reporting(cid)
    mouse.controls.divert(cid, enabled=True, raw_xy=True)
    try:
        pressed = False
        while True:
            for report in mouse.device.read_notifications(timeout=0.5):
                event = mouse.controls.decode_event(report)
                if isinstance(event, DivertedButtonsEvent):
                    down = cid in event.cids
                    if down and not pressed:
                        recognizer.press(cid)
                    elif pressed and not down:
                        for gesture in recognizer.release(cid):
                            print(gesture.key, gesture.dx, gesture.dy)
                            mouse.haptics.play("damp_state_change")
                    pressed = down
                elif isinstance(event, RawMouseMoveEvent) and pressed:
                    recognizer.move(cid, event.dx, event.dy)
    finally:
        mouse.controls.restore(before)
```

More runnable examples are in [`examples/`](examples): direct haptic playback, gesture watching, and a small radial menu selector.

## Haptic waveform catalog

Feature `0x19B0` function 4 plays a fixed firmware waveform. The capability mask on an MX Master 4 advertises `0x08007fff`: IDs 0–14 plus 27.

| ID | Name | Typical use |
| --- | --- | --- |
| `0x00` | `SHARP_STATE_CHANGE` | crisp tick (`TICK` alias) |
| `0x01` | `DAMP_STATE_CHANGE` | soft state change / action confirm |
| `0x02` | `SHARP_COLLISION` | distinct click (`CLICK` alias) |
| `0x03` | `DAMP_COLLISION` | soft click |
| `0x04` | `SUBTLE_COLLISION` | light boundary tick (`SOFT_CLICK` alias) |
| `0x05` | `HAPPY_ALERT` | pleasant notification |
| `0x06` | `ANGRY_ALERT` | buzz / rejection (`BUZZ` alias) |
| `0x07` | `COMPLETED` | task complete |
| `0x08` | `SQUARE` | square-wave pattern |
| `0x09` | `WAVE` | wave pattern |
| `0x0a` | `FIREWORK` | burst |
| `0x0b` | `MAD` | intense buzz |
| `0x0c` | `KNOCK` | knock pattern |
| `0x0d` | `JINGLE` | short jingle |
| `0x0e` | `RINGING` | long ring (`NOTIFICATION` alias) |
| `0x1b` | `WHISPER_COLLISION` | very subtle tick |

```bash
mx4 haptic waveforms          # support bits read from your device
mx4 haptic demo               # feel every advertised waveform
mx4 haptic level 80           # intensity 0..100; 0 disables
mx4 haptic config --power-save --intensity 60
mx4 haptic on|off
```

## The Actions Ring

The ring itself is a **host-side UI**; there is no separate HID++ "Actions Ring" feature in the observed feature table. The mouse contributes three things:

1. the Sense Panel control (`0x01a0`) with raw XY while held,
2. a configurable press-force threshold (`0x19c0`),
3. the haptic motor (`0x19b0`).

`RadialSelector(slots=8, deadzone=80)` maps the held vector to a slot around the pointer, and `GestureRecognizer` emits direction changes you can pair with a tick waveform. That is enough to build a Logi-style wheel with any toolkit; this repo does not bundle a compositor overlay. Use `on_tick = "subtle_collision"` in the config for feedback while sliding.

## CLI cheat sheet

```
mx4 status [--json]                       battery, haptics, force, controls
mx4 features                              full feature table
mx4 probe [--json]                        deep diagnostic dump for bring-up/bug reports
mx4 haptic status|waveforms|play|demo     haptic engine
mx4 haptic level 60 | on | off
mx4 haptic config --enable --no-power-save --intensity 70
mx4 force show | force set 5200 [--button 0]
mx4 controls list | controls show 0x00c3
mx4 watch [--cid 0x00c3] [--no-raw-xy] [--threshold 100]
mx4 actions                               built-in action names and keys
mx4 config path|init|show|default
mx4 doctor [--json]
mx4 daemon [--config PATH] [--dry-run] [-v]
```

## Protocol & reverse engineering

The wire format, function tables, payload layouts, evidence, and open questions are documented in [docs/protocol.md](docs/protocol.md). Short version:

* HID++ 2.0 / 4.5, long report `0x11` (20 bytes) and short `0x10` (7 bytes), receiver slots `1..6`, direct Bluetooth `0xFF`.
* Runtime feature indexes are discovered from Root (`0x0000`); IDs such as `0x19B0` are never hard-coded as indexes.
* MX Master 4 WPID is `0xB042`; observed control IDs are middle `0x0052`, back `0x0053`, forward `0x0056`, gesture `0x00C3`, SmartShift `0x00C4`, Sense Panel `0x01A0`.
* Haptic functions: 0 capabilities, 1 get config, 2 set config, 3 engine status, 4 play waveform.
* Force Sensing Button: 0 count, 1 metadata (`flags, default, max, min` as four big-endian u16), 2 get threshold, 3 set threshold.
* Reprog Controls V4: 0 count, 1 control info, 2 get reporting, 3 set reporting, 4 capabilities, 5 reset. Broadcast function 0 = pressed CIDs, function 1 = signed `dx,dy`, function 4 = raw wheel.

## Gentoo / GNOME notes

* **Bluetooth vs Bolt:** both are supported. Linux Bluetooth exposes the HID++ vendor interface as its own hidraw node with report ID `0x11`; the SDK finds it by descriptor, not by a hard-coded `/dev/hidrawN`.
* **Wayland:** key injection uses `/dev/uinput`, so Super-based GNOME shortcuts work without X11 tools. No GNOME Shell extension is required for the built-in gesture bindings.
* **Coexistence:** Solaar can stay installed; replies are matched by the SDK's own software-ID nibble. Don't run this daemon alongside another tool that diverts the same two controls (for example a logiops config that binds `0x00c3`/`0x01a0`).
* **Power saving:** the mouse drops temporary diversions when it sleeps or reconnects; the daemon re-applies them on reconnect. Waking the mouse with a click may drop the first packet — press again if the first gesture after idle is missed.
* **Python:** 3.11+ (uses stdlib `tomllib`). On Gentoo, `emerge dev-lang/python dev-python/pytest` if you prefer system packages; the package itself has no runtime dependencies.

Full setup, udev rules for systemd and OpenRC + elogind, the group-permission fallback, autostart, and troubleshooting: [docs/gentoo-gnome.md](docs/gentoo-gnome.md). SDK/API details: [docs/api.md](docs/api.md).

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m pytest
```

Tests never touch hardware. `tests/test_hardware.py` contains opt-in checks that run only with `MX4_HARDWARE=1` on a machine with the mouse attached.

## Credits & prior art

This SDK would not exist without the people who probed the hardware first:

* [Solaar](https://github.com/pwr-Solaar/Solaar) — HID++ feature decoding, haptic waveform names, force-sensing layout.
* [OpenLogi](https://github.com/AprilNEA/OpenLogi) / [openlogi.org](https://openlogi.org/docs/devices/mx-master-4) — HapticFeedback `0x19B0`, ForceSensingButton `0x19C0`, ReprogControls V4 details, Logi Options+ analysis.
* [logi-tune-linux](https://github.com/renangraciano/logi-tune-linux) — MX Master 4 hardware probing, waveform feel catalog, control table.
* [mx4_linux](https://github.com/A-Common-Guy/mx4_linux) and [WhiteKr/mx4](https://github.com/WhiteKr/mx4) — Linux gesture/ring implementations and GNOME integration patterns.
* [logiops issue #520](https://github.com/PixlOne/logiops/issues/520) — MX Master 4 CID map and observed feature table.

Protocol facts are reused with attribution; the implementation here is original and MIT-licensed. Logitech and MX Master are trademarks of Logitech International; this project is unaffiliated.

## License

MIT — see [LICENSE](LICENSE).