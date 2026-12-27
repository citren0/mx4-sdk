# Gentoo + GNOME setup and bring-up

Target: a Logitech MX Master 4 connected by **Bluetooth** or a **Logi Bolt receiver**, on Gentoo with GNOME (Wayland or X11). The SDK has no runtime dependencies beyond Python 3.11+; the daemon uses `/dev/uinput` for desktop shortcuts so it works under Wayland without X11 tools.

## 1. Prerequisites

```bash
sudo emerge --ask dev-lang/python dev-vcs/git
# Only if your Python lacks venv/pip:
# sudo emerge --ask dev-python/pip dev-python/virtualenv
```

The kernel needs `uinput`. On most Gentoo kernels it is a module or built in; check and load it:

```bash
ls -l /dev/uinput || sudo modprobe uinput
# Load it on every boot:
echo uinput | sudo tee /etc/modules-load.d/uinput.conf
```

## 2. Install the SDK in a virtualenv

```bash
cd ~
git clone https://github.com/citren0/mx4-sdk.git
cd mx4-sdk
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"       # or: pip install .
```

`pip install -e` keeps the checkout editable, which is convenient while validating on a new unit. Re-run `./scripts/install-systemd-user.sh` if you later move the checkout or recreate `.venv`.

Confirm the CLI and tests:

```bash
mx4 --version
python -m pytest
```

## 3. Device permissions

The SDK needs read/write access to the mouse's hidraw node and to `/dev/uinput`. The recommended udev rule tags both with `uaccess`. This tag is not systemd-only: it is implemented by logind-compatible seat managers, including **systemd-logind** and **elogind** (the normal Gentoo OpenRC + elogind setup). The seat manager grants an ACL on the node to the user with the active seat session.

```bash
sudo install -m 0644 packaging/udev/99-mx4.rules /etc/udev/rules.d/99-mx4.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
# Now unplug and re-plug the Bolt receiver, or disconnect/reconnect Bluetooth.
```

The installed rule is:

```udev
KERNEL=="hidraw*", ATTRS{idVendor}=="046d", TAG+="uaccess"
KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"
```

Re-plug the mouse/receiver and re-login if `/dev/uinput` still has the old permissions. On some elogind versions a uaccess ACL is (re)applied on session/seat activation or VT switch rather than immediately on rule reload. Verify:

```bash
getfacl /dev/hidraw* 2>/dev/null | sed -n '1,80p'
getfacl /dev/uinput
```

You want to see an entry such as `user:<your-user>:rw-` on the hidraw node and `/dev/uinput`. If it is there, skip the fallback below.

`TAG+="uaccess"` also requires your udev implementation to have uaccess/ACL support. This works with Gentoo's systemd-utils `udev` plus elogind in the common case; old `sys-fs/eudev` builds historically lacked the built-in uaccess handler, so check the ACL rather than assuming.

### Group-permission fallback (OpenRC without elogind, eudev, or no ACL)

If `getfacl` does not show your user, or you run OpenRC without elogind/logind, use fixed group permissions. Remove the uaccess rule first, then create `/etc/udev/rules.d/99-mx4-group.rules`:

```udev
KERNEL=="hidraw*", ATTRS{idVendor}=="046d", MODE="0660", GROUP="plugdev"
KERNEL=="uinput", SUBSYSTEM=="misc", MODE="0660", GROUP="plugdev", OPTIONS+="static_node=uinput"
```

Then:

```bash
sudo rm -f /etc/udev/rules.d/99-mx4.rules
sudo groupadd -f plugdev
sudo usermod -aG plugdev "$USER"
sudo udevadm control --reload-rules
sudo udevadm trigger --action=add --subsystem-match=misc --sysname-match=uinput --settle
sudo udevadm trigger
```

Log out and back in, then check that your user is in the group (`id`) and that the nodes show the right group (`ls -l /dev/uinput /dev/hidraw*`). Both rules use `plugdev` so one group membership is enough. Do **not** install both the uaccess and group rules at once.

## 4. First hardware bring-up

With the mouse awake (press a button), run:

```bash
mx4 doctor
mx4 probe --json > ~/mx4-probe.json
mx4 status
```

A healthy `doctor` run ends with `All required checks passed.` The probe JSON is the ground truth for your firmware: identity, full feature table, haptic capabilities/config/status, force button metadata, and every control row with its reporting state.

If `doctor` finds no hidraw node, inspect the bus:

```bash
ls -l /dev/hidraw*
for d in /sys/class/hidraw/hidraw*; do
  echo "== $d"
  cat "$d/device/uevent" 2>/dev/null
  wc -c < "$d/device/report_descriptor" 2>/dev/null
done
```

A usable node is Logitech (`HID_ID` vendor `0000046D`) and its report descriptor declares report ID `0x11`.

### Test the haptic motor

```bash
mx4 haptic status
mx4 haptic waveforms       # IDs your unit advertises; MX Master 4 normally 0..14 + 27
mx4 haptic play happy_alert
mx4 haptic demo
mx4 haptic level 70
mx4 haptic config --power-save
```

`happy_alert` and `completed` are easy to feel; `subtle_collision` is intentionally quiet. If the motor does nothing, `mx4 haptic status` will show whether the engine is enabled and whether function 3 reports "not ready". Try `mx4 haptic on` and an intensity of 100.

### Test the buttons and gestures

```bash
mx4 controls list
mx4 controls show 0x00c3      # gesture button
mx4 controls show 0x01a0      # Sense Panel
mx4 force show
mx4 watch                     # watches both controls; Ctrl+C restores their state
```

While `watch` runs, hold the gesture button and flick left/right/up/down, then tap it. You should see `pressed`, direction changes once the threshold is crossed, and a final `swipe_*` / `tap` / `hold` line. The watcher temporarily diverts the controls and restores their prior reporting state on exit.

Useful options:

```bash
mx4 watch --cid 0x00c3 --threshold 80 --hold-ms 500
mx4 watch --no-raw-xy          # tap/hold only, cursor is not frozen
```

Raw counts depend on DPI and surface; tune `threshold` (default 100) and `hold_ms` (default 450) until flicks register reliably without firing on small jitters.

### Check the Sense Panel force threshold

```bash
mx4 force show
mx4 force set 5200             # must be inside the range printed by `force show`
mx4 force show
```

The units are raw device values, not percentages or grams. If the button reports read-only, the SDK refuses to write; if the value is outside the range, it raises before sending anything.

## 5. Run the gesture + haptic daemon

```bash
mx4 config init                # ~/.config/mx4/config.toml
$EDITOR ~/.config/mx4/config.toml
mx4 daemon -v                  # foreground first; Ctrl+C restores the mouse
```

Defaults:

| Control | Tap | Swipe left / right | Swipe up | Swipe down |
| --- | --- | --- | --- | --- |
| Gesture button `0x00c3` | App grid (`Super+A`) | Workspace prev / next (`Super+PgUp/PgDn`) | Show desktop (`Super+D`) | Minimize (`Super+H`) |
| Sense Panel `0x01a0` | Overview (`Super`) | Workspace prev / next | Show desktop | Minimize |

Adjust bindings in the config; `mx4 actions` lists every built-in name. Binding syntax:

```toml
bindings = { tap = "app_grid", swipe_left = "cmd:playerctl previous", swipe_right = "keys:SUPER+PAGEDOWN", hold = "none" }
```

`mx4 config show` validates the file and reports invalid keys, actions, CIDs, or ranges before the daemon starts.

### systemd user service

```bash
. .venv/bin/activate              # so `command -v mx4` resolves to the venv
./scripts/install-systemd-user.sh
systemctl --user enable --now mx4d
systemctl --user status mx4d
journalctl --user -u mx4d -f
```

The helper records the absolute `mx4` path in `~/.config/systemd/user/mx4d.service`. Re-run it after moving the checkout or recreating the virtualenv. The unit starts after `graphical-session.target` and restarts on crashes; config errors exit with status 2 and are not restart-looped.

### OpenRC / GNOME autostart without user systemd

Use the Desktop Entry helper:

```bash
. .venv/bin/activate
./scripts/install-autostart.sh
# or pin the executable explicitly:
# MX4_BIN=$PWD/.venv/bin/mx4 ./scripts/install-autostart.sh
```

This writes `~/.config/autostart/mx4-daemon.desktop`. Log out and back in. GNOME will start `mx4 daemon` with your graphical session. To debug, stop it and run `mx4 daemon -v` in a terminal.

## 6. GNOME shortcut notes

The built-in actions send these shortcuts through a virtual uinput keyboard:

| Action | Keys | GNOME meaning |
| --- | --- | --- |
| `overview` | `Super` | Activities overview |
| `app_grid` | `Super+A` | Show applications |
| `workspace_prev` / `workspace_next` | `Super+Page_Up` / `Super+Page_Down` | Switch workspace |
| `show_desktop` | `Super+D` | Show desktop |
| `minimize` | `Super+H` | Minimize window |
| `lock` | `Super+L` | Lock screen |
| `screenshot` | `Print` | Screenshot UI |
| `terminal` | `Ctrl+Alt+T` | Only if you have a terminal shortcut bound to it |

If a shortcut differs in your GNOME version or has been changed in Settings → Keyboard, either restore the GNOME default or edit the corresponding binding in `config.toml`. Because injection is through `/dev/uinput`, the compositor treats these as real keyboard events on both Wayland and X11.

## 7. Coexistence and lifecycle

* **Solaar** can stay installed. HID++ replies are matched on the SDK's software ID, and Solaar only touches the features it manages. Both can read the device.
* **logiops / logid**, other MX4 daemons, and Logi Options+ must not divert `0x00c3` or `0x01a0` at the same time. Diversion state is shared device state; two consumers will fight over press events.
* Temporary diversion and raw-XY reporting are **volatile**: they reset when the mouse sleeps, reconnects, or changes hosts. The daemon notices the disconnect, reconnects, and re-applies them. A clean Ctrl+C / `systemctl --user stop mx4d` restores the reporting state and haptic configuration it found.
* The first packet on a sleeping wireless link can be lost. If the first gesture after idle is missed, a normal click to wake the mouse is expected; the daemon retries pings/settings on reconnect.
* The daemon does not persist Logi Options+ style per-app profiles. It is an SDK + one opinionated daemon; use the Python API for custom overlays, per-app logic, or an Actions Ring.

## 8. Actions Ring and custom overlays

There is no bundled ring overlay. The protocol pieces are exposed so you can build one:

* `examples/radial_menu.py` — hold the Sense Panel, slide, get an 8-slot selection with haptic ticks.
* `RadialSelector(slots, deadzone, start_angle_deg)` — vector → slot mapping.
* `on_tick` in the config — waveform while crossing gesture regions.
* `mx4.controls.divert(0x01A0, enabled=True, raw_xy=True)` — raw thumb movement.

GNOME Shell does not support wlr-layer-shell; a ring drawn by a normal Wayland client cannot position itself at the pointer. A real overlay on GNOME needs either a small Shell extension (like OpenLogi's GNOME extension) or XWayland placement tricks (like mx4_linux). The SDK deliberately stays out of compositor-specific windowing.

## 9. Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `permission denied` opening `/dev/hidrawN` | udev rule not installed/applied, or uaccess is unavailable. Install the right rule, re-plug, re-login, and check `getfacl`; use the group fallback if no ACL appears. |
| `cannot open /dev/uinput: permission denied` | Install the uinput udev rule (or group rule), reload udev, re-login. Ensure the `uinput` module is loaded. |
| `no Logitech HID++ hidraw node found` | Mouse is off/asleep, paired but not connected, or connected through a hub/VM without hidraw passthrough. Press a button and check `/sys/class/hidraw`. |
| `a HID++ device answered, but none exposed required feature 0x19b0` | Another Logitech device (not an MX Master 4) answered. Pin the right node with `--path /dev/hidrawN` and `--index`. |
| Haptic play raises `HID++ error 0x02 INVALID_ARGUMENT` | Firmware rejected the waveform ID. Run `mx4 haptic waveforms`; use only advertised IDs. |
| `mx4 watch` prints no events | Control not divertable / already held by another daemon; or wrong pairing slot. Run `mx4 controls show <cid>` and stop other daemons. |
| Gestures trigger on tiny movements | Lower `threshold`? No: raise `threshold` (more counts required), or shorten/disable `hold`/move. Check DPI changes. |
| Swipes trigger in the wrong direction | Tune `threshold`; check `mx4 watch` deltas; macros/DPI changes affect sensor counts, not sign. |
| Daemon exits immediately | Run `mx4 daemon -v`; usually a config error (reported by `mx4 config show`) or permission error. |
| Works via Bolt, not Bluetooth | Some Bluetooth stacks expose only the standard HID collections; verify the vendor node has report ID `0x11`. Use the Bolt receiver if the vendor interface is absent. |

## 10. Uninstall

```bash
systemctl --user disable --now mx4d 2>/dev/null || true
rm -f ~/.config/systemd/user/mx4d.service ~/.config/autostart/mx4-daemon.desktop
sudo rm -f /etc/udev/rules.d/99-mx4.rules /etc/udev/rules.d/99-mx4-openrc.rules
sudo udevadm control --reload-rules
rm -rf ~/mx4-sdk              # if you cloned it there
```

Your `~/.config/mx4/config.toml` is intentionally left untouched.