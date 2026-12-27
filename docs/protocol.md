# MX Master 4 HID++ protocol notes

This is the protocol model implemented by `mx4-sdk`: what was established from public reverse-engineering, which parts are cross-checked across independent projects, and which bytes remain unknown. Nothing here is a Logitech specification; feature `0x19B0` is not documented publicly at all.

## Confidence levels used below

| Mark | Meaning |
| --- | --- |
| **Verified** | Independently decoded from hardware captures and implemented by at least two unrelated projects, with matching field layouts. |
| **Observed** | Reported by one hardware probe or Options+ analysis; consistent with the other implementations read for this SDK, but no second independent capture is available here. |
| **Open** | Bytes are exposed raw; semantics are not claimed. |

No physical MX Master 4 was attached while writing this repository, so **nothing here is a first-party capture**. The SDK's protocol layer is unit-tested against synthetic reports built from these layouts. The first hardware run should start with `mx4 probe --json` and archive its output; that output is the ground truth for your firmware.

## 1. Device identity and transports

| Property | Value | Confidence |
| --- | --- | --- |
| Vendor ID | `0x046D` (Logitech) | Verified |
| MX Master 4 WPID / Bluetooth PID | `0xB042` | Verified |
| HID++ protocol | 2.0, reported as 4.5 by Root ping | Verified |
| Bluetooth vendor usage page | `0xFF43` | Observed |
| Short report | report ID `0x10`, 7 bytes total | Verified |
| Long report | report ID `0x11`, 20 bytes total | Verified |
| Direct Bluetooth device index | `0xFF` | Verified |
| Bolt / Unifying receiver device indexes | `1..6` (pairing slots) | Verified |
| 2.4 GHz / Bluetooth model registry id | `0x2B042` (not what `0x0003` returns directly) | Observed |

Linux exposes the vendor interface as `/dev/hidrawN`. A receiver has one such node shared by all paired devices; a directly connected Bluetooth mouse has its own node. Discovery in this SDK reads `/sys/class/hidraw/*/device/uevent` and `report_descriptor`, keeps Logitech nodes that declare report ID `0x11`, and records whether report ID `0x10` is also declared. Some links only declare the 20-byte report; `HIDPPDevice` widens short requests to long reports automatically in that case.

## 2. Framing and error replies

A long request/response is:

```
11 | device_index | feature_index | function:4 software_id:4 | payload[16]
```

A short report is the same with report ID `0x10` and a 3-byte payload.

* `feature_index` is a **runtime index** from Root (`0x0000`), not a feature ID such as `0x19B0`. Feature indexes are fixed for the life of a connection but must never be hard-coded.
* `software_id` identifies the client transaction and lets concurrent HID++ tools coexist. `0` is reserved for unsolicited device notifications. This SDK defaults to `0x0A` and matches replies on the complete header.
* A feature error reply sets `feature_index = 0xFF`; the byte that normally holds `function:4 software_id:4` carries the **request's feature index**; payload byte 0 repeats the request's transaction byte and payload byte 1 is the error code.

Error codes:

| Code | Name |
| --- | --- |
| `0x00` | NO_ERROR |
| `0x01` | UNKNOWN |
| `0x02` | INVALID_ARGUMENT |
| `0x03` | OUT_OF_RANGE |
| `0x04` | HW_ERROR |
| `0x05` | LOGITECH_INTERNAL |
| `0x06` | INVALID_FEATURE_INDEX |
| `0x07` | INVALID_FUNCTION_ID |
| `0x08` | BUSY |
| `0x09` | UNSUPPORTED |

Receivers also emit HID++ 1.0-style errors in a short report with feature byte `0x8F`; the remaining layout mirrors the above (request feature index, request transaction, error code). This typically means the target pairing slot is offline. The SDK decodes both shapes.

### Root (`0x0000`, always feature index 0)

| Function | Request | Reply | Confidence |
| --- | --- | --- | --- |
| `0` getFeature | feature ID (u16 BE) | `index, type, version, …`; `index = 0` means absent | Verified |
| `1` ping | `00 00 marker` | `protocol_major, protocol_minor, marker, …` | Verified |

The SDK's ping retries because the first packet on a sleeping wireless link is often dropped. A late reply to an abandoned request is drained and discarded before the next request so it cannot be mistaken for a fresh reply.

### FeatureSet (`0x0001`)

| Function | Request | Reply | Confidence |
| --- | --- | --- | --- |
| `0` count | empty | `count` (features excluding Root) | Verified |
| `1` getFeature | `index` | `feature_id (u16 BE), type, version, …` — long reply | Verified |

The MX Master 4 feature table observed by logiops issue #520 (feature index → feature ID) is:

```
01: 0001 FeatureSet          02: 0003 DeviceInformation   03: 0005 DeviceName
04: 1d4b WirelessStatus      05: 0020 Reset               06: 0021 CryptoIdentifier
07: 0007 FriendlyName        08: 0011                    09: 1004 UnifiedBattery
0a: 1701 (unknown)           0b: 19b0 HapticFeedback      0c: 19c0 ForceSensingButton
0d: 1b04 ReprogControlsV4    0e: 1814 ChangeHost          0f: 1815 HostsInfo
10: 2250                     11: 2111 SmartShiftEnhanced  12: 2121 HiResWheel
13: 2150 Thumbwheel          14: 2201 AdjustableDpi      15: 2251
16: 00d1                     17..2d: hidden/internal features (1802, 1803, 1807,
1816, 1805, 1830, 1891, 18a1, 1e00, 1e02, 1e22, 1e30, 1602, 1eb0, 1861, 9205,
9201, 9300, 9401, 9402, 9001, 18b1, 18c0)
```

Treat indexes as illustrative only. `mx4 features` enumerates the actual table from the device.

## 3. Haptic Feedback — `0x19B0`

This feature is absent from Logitech's public HID++ documents. The layouts below are cross-checked against Solaar, OpenLogi, logi-tune-linux, and mx4_linux.

| Function | Wire fn byte | Request | Reply | Confidence |
| --- | --- | --- | --- | --- |
| `0` getCapabilities | `0x00` | — | 8+ bytes; bytes 4..8 are a big-endian u32 waveform bitmask | Verified |
| `1` getConfig | `0x10` | — | `flags, intensity, (step<<4)\|count, …` | Verified |
| `2` setConfig | `0x20` | `flags, intensity, 0x00` | same layout as getConfig, reflecting what firmware applied | Verified |
| `3` getStatus | `0x30` | — | byte 0 is `0` when playback is allowed; other values refuse play | Observed (Options+ analysis) |
| `4` playWaveform | `0x40` | `waveform_id` (+ ignored padding) | echoes the waveform id | Verified |

### Capabilities

A real MX Master 4 replies to function 0 with:

```
00 01 00 3c 08 00 7f ff
```

* Bytes 0..3 (`00 01 00 3c`) are not decoded; preserve them when reporting.
* Bytes 4..8 form the mask `0x08007FFF`: bits 0–14 and bit 27 are set. Bit *N* corresponds to waveform ID *N*.

Some projects counted "15 waveforms" because they only tested IDs 0–14; ID 27 (`0x1B`) is a separate advertised bit and Solaar names it `WHISPER_COLLISION`.

### Configuration

`flags` is a bitfield:

* bit 0: firmware haptic playback enabled
* bit 1: battery-saving haptic mode
* other bits: unnamed; **preserve them on every write**

`intensity` is `0..100`. Byte 2 packs `level_step` in the high nibble and `level_count` in the low nibble. The set function's reply is the device's resulting state, not an echo of the request: firmware may normalize intensity or refuse a flag. The SDK returns the reply state.

To disable the motor, Logi Options+/Solaar write `enabled=0` while retaining an intensity (Solaar uses 50). Intensity 0 is inside the accepted range but "disabled" is controlled by bit 0.

### Waveform catalog

| ID | Name | Notes |
| --- | --- | --- |
| `0x00` | `SHARP_STATE_CHANGE` | crisp tick |
| `0x01` | `DAMP_STATE_CHANGE` | soft state change / confirmation |
| `0x02` | `SHARP_COLLISION` | distinct click |
| `0x03` | `DAMP_COLLISION` | damped click |
| `0x04` | `SUBTLE_COLLISION` | light tick, good for repeated boundaries |
| `0x05` | `HAPPY_ALERT` | pleasant notification |
| `0x06` | `ANGRY_ALERT` | buzz / rejection |
| `0x07` | `COMPLETED` | task complete |
| `0x08` | `SQUARE` | square-wave pattern |
| `0x09` | `WAVE` | wave pattern |
| `0x0A` | `FIREWORK` | burst |
| `0x0B` | `MAD` | intense vibration |
| `0x0C` | `KNOCK` | knock pattern |
| `0x0D` | `JINGLE` | short melody |
| `0x0E` | `RINGING` | long ring |
| `0x1B` | `WHISPER_COLLISION` | very subtle tick |

The names come from Solaar's `HapticWaveForms` constant. The feel descriptions in logi-tune-linux's catalog (firmware `RBM 27.03.B0019`) map IDs 0–14 to tick / click / vibration / multi-click / extended families; a haptic motor cannot be measured in software, so those are subjective.

## 4. Force Sensing Button — `0x19C0`

The thumb-rest Sense Panel's press threshold. Raw units are device-specific; they are not percentages or gram-force.

| Function | Request | Reply | Confidence |
| --- | --- | --- | --- |
| `0` count | — | `button_count` | Verified |
| `1` getButtonInfo | `index` | long reply: `flags:u16, default:u16, maximum:u16, minimum:u16` (all BE) | Verified |
| `2` getButtonConfig | `index` | `current:u16` BE | Verified |
| `3` setButtonConfig | `index, current:u16 BE` | acknowledgement only | Verified |

* `flags` is a big-endian u16; bit 0 (`0x0001`) means the threshold is changeable. Other bits are preserved.
* The field order is **default, maximum, minimum** — the reverse of what many people expect. A default outside `minimum..maximum`, or `maximum < minimum`, is treated as an invalid reply.
* Function 3's reply only acknowledges the request, so the SDK always reads function 2 afterwards to return the value the device actually reports.

## 5. Reprog Controls V4 — `0x1B04`

This feature exposes every physical and virtual control, lets a host temporarily divert them into HID++ notifications, and emits raw XY/raw wheel data while selected controls are held.

| Function | Request | Reply | Confidence |
| --- | --- | --- | --- |
| `0` getCount | — | `count` | Verified |
| `1` getCidInfo | `index` | long reply (below) | Verified |
| `2` getCidReporting | `cid:u16 BE, 0` | `cid, flags, remap:u16, extra_flags, …` | Verified |
| `3` setCidReporting | 16-byte payload (below) | echo of changed fields | Verified |
| `4` getCapabilities | — | bit 0: supports reset-all (v6 firmware) | Verified |
| `5` resetAllCidReportSettings | — | acknowledgement | Verified |

`getCidInfo` long reply:

```
bytes 0..1  cid (u16 BE)
bytes 2..3  task_id (u16 BE)
byte  4     primary flags (low byte)
byte  5     position
byte  6     group
byte  7     group mask
byte  8     additional flags (high byte)
```

Flags (u16):

| Bit | Meaning |
| --- | --- |
| 0 | mouse/pointer control |
| 1 | function key |
| 2 | hotkey |
| 3 | Fn toggle |
| 4 | reprogrammable |
| 5 | divertable |
| 6 | persistently divertable |
| 7 | virtual control |
| 8 | raw XY supported |
| 9 | force raw XY supported |
| 10 | analytics key events supported |
| 11 | raw wheel supported |

### MX Master 4 control IDs

From the logiops issue #520 hardware map, confirmed by the Linux projects:

| CID | Control |
| --- | --- |
| `0x0052` | middle click (wheel press) |
| `0x0053` | back |
| `0x0056` | forward |
| `0x00C3` | gesture button |
| `0x00C4` | SmartShift button behind the wheel |
| `0x01A0` | Sense Panel / thumb rest button (Actions Ring on Windows) |

`0x01A0` is reported as a normal divertable control with raw-XY support. There is no dedicated "Actions Ring" HID++ feature in the observed table; the ring is host software combining `0x01A0` + raw XY + `0x19B0` (+ optional `0x19C0` force tuning).

### Reporting state (`getCidReporting`)

```
bytes 0..1  cid
byte  2     bit0 diverted, bit2 persistently diverted, bit4 raw XY, bit6 force raw XY
bytes 3..4  remap CID (0 means self / no remap)
byte  5     bit0 analytics key events, bit2 raw wheel
```

### Writing state (`setCidReporting`, 16-byte long payload)

Each optional field is a value bit plus an adjacent "valid" bit. Fields whose valid bit is 0 are left unchanged.

```
bytes 0..1  cid
byte 2      bit0 diverted value,        bit1 diverted valid
            bit2 persistent value,      bit3 persistent valid
            bit4 raw XY value,          bit5 raw XY valid
            bit6 force raw XY value,    bit7 force raw XY valid
bytes 3..4  remap CID (0 = keep current remap)
byte 5      bit0 analytics value,       bit1 analytics valid
            bit2 raw wheel value,       bit3 raw wheel valid
bytes 6..15 zero
```

Common byte-2 values:

| Desired change | Byte 2 |
| --- | --- |
| divert on | `0x03` |
| divert on + raw XY on | `0x33` |
| clear raw XY only | `0x20` |
| divert off | `0x02` |
| divert off + raw XY off | `0x22` |

The reply echoes `cid` plus only the fields that were changed (each with its valid bit set). A reply naming a different CID is rejected as a stale/mismatched reply.

### Notifications (software ID 0)

| Function | Meaning | Payload |
| --- | --- | --- |
| `0` | diverted buttons — the complete set currently pressed | four u16 CIDs, zero-padded |
| `1` | raw mouse XY while a raw-XY control is held | `dx:i16, dy:i16` big-endian |
| `2` | analytics key events | five entries of `cid:u16, event:u8` |
| `4` | raw wheel while a raw-wheel control is held | `(resolution<<4)\|periods, delta:i16` |

Important consequences:

* Function 0 is a **state snapshot**, not a down/up event. Diff it against the previous snapshot to get press and release edges.
* Raw XY notifications do not carry a CID and are reported while any raw-XY-diverted control is held. The pointer cursor is frozen while raw XY is active on the control, which is what makes thumb gestures usable. Divert only one raw-XY control at a time if you need unambiguous routing; this SDK routes movement to every currently pressed raw-XY control.
* Raw deltas are sensor counts. mx4_linux measured roughly 100 counts ≈ 2.5 mm at 1000 DPI; treat thresholds as tunable per DPI/surface.
* Temporary diversion resets when the mouse sleeps/reconnects. The daemon re-applies it on reconnect and restores the original reporting state on clean shutdown.

## 6. Gesture recognition semantics

The SDK does not rely on any firmware "gesture" recognition. It diverts a control with raw XY and runs this state machine:

1. On press: record time and zero accumulated `dx, dy`.
2. On raw move: accumulate. Once `max(|dx|,|dy|) >= threshold`, choose the dominant axis; a hysteresis factor (default 1.2) prevents a diagonal from flapping between axes. Emit a direction change only when it actually changes.
3. On release: if a direction ever crossed the threshold, report `swipe_<dir>`; otherwise, if held at least `hold_ms`, report `hold`; otherwise `tap`.

This gives `tap`, `hold`, `swipe_left`, `swipe_right`, `swipe_up`, `swipe_down` — enough to bind the gesture button, and enough for the common Actions Ring gestures (tap = click, flick = sector). `RadialSelector` maps a vector to `N` sectors with slot 0 straight up by default.

## 7. Identity and battery

### Device Information — `0x0003`

Function 0 returns: `entity_count, unit_id[4], ?, transport_flags, model_id[3] (u16 BE each), extended_model_id, capabilities`. On an MX Master 4, `extended_model_id = 0x01` and one model-ID entry is `0xB042`; OpenLogi notes the registry id `2B042` is not what the firmware field literally contains.

Function 1 returns firmware info for an entity: `type, prefix[3] ASCII, version (packed BCD u16: number/revision), build (packed BCD u16), active flag, 7 transport-specific bytes`. For the active main application, the first two transport bytes are the link PID. Non-BCD version fields are read as binary (Options+ compatibility); e.g. `0x010A` becomes 2.66.

### Device Name — `0x0005`

Function 0 = name length; function 1 = chunk starting at the given byte offset (up to 3 chars on a short reply, 16 on a long reply); function 2 = device type (3 = mouse). The SDK joins chunks before UTF-8 decoding.

### Unified Battery — `0x1004`

Function 1 returns `percent, level_enum, charging_status, …`:

* `level_enum`: `1` critical, `2` low, `4` good, `8` full.
* `charging_status`: `0` discharging, `1` charging, `2` charging nearly full, `3` full, `4` charging slowly, `5` invalid battery, `6` thermal error, `7` charging error.

## 8. Open questions / things to verify on hardware

* Bytes 0..3 of `0x19B0` capabilities (`00 01 00 3c`): possible amplitude/duration limits, never decoded. Writing extra bytes to function 4 is ignored by firmware.
* Function `0x19B0` status semantics beyond "byte 0 = 0 means ready" are unknown.
* Features `0x1701` and `0x00D1` remain unidentified in public notes.
* Whether every MX Master 4 firmware advertises `0x1B` (`WHISPER_COLLISION`) in the capability mask; use `mx4 haptic waveforms` to see your unit's mask.
* Real-world gesture thresholds vary with DPI and surface; the default 100 counts / 450 ms is a starting point, not a calibrated value.
* The force threshold default and range seen in public notes (4071–6768, default 5089) are one unit's values. Read yours with `mx4 force show`.

## 9. Sources

* Solaar — <https://github.com/pwr-Solaar/Solaar> (HID++ feature constants, `HapticWaveForms`, `HapticLevel`, `ForceSensingButton`).
* OpenLogi — <https://github.com/AprilNEA/OpenLogi>, <https://openlogi.org/docs/devices/mx-master-4> (`0x19B0` and `0x19C0` typed implementations, ReprogControls V4 decoding, Options+ 2.8 analysis).
* logi-tune-linux — <https://github.com/renangraciano/logi-tune-linux> (hardware probe on firmware `RBM 27.03.B0019`, waveform feel catalog, 15-vs-27 waveform observation).
* mx4_linux — <https://github.com/A-Common-Guy/mx4_linux> (Linux hidraw transport, gesture recognition and Actions Ring implementation).
* WhiteKr/mx4 — <https://github.com/WhiteKr/mx4> (GNOME/Wayland daemon patterns, 16 waveform table).
* logiops issue #520 — <https://github.com/PixlOne/logiops/issues/520> (MX Master 4 CID map and feature table).
* macOS protocol notes — <https://github.com/bra1nDump/logi-mx-master-gorgeous-action-ring/blob/main/PROTOCOL.md>.
