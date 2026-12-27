#!/usr/bin/env python3
"""Play a few MX Master 4 haptic waveforms through the SDK."""

from __future__ import annotations

import time

from mx4 import MX4, Waveform


def main() -> None:
    with MX4.open() as mouse:
        battery = mouse.battery()
        print(f"{mouse.name()}: {battery.percent}% ({battery.charging_name})")
        configuration = mouse.haptics.configuration()
        print(
            f"haptics enabled={configuration.enabled} intensity={configuration.intensity} "
            f"power_save={configuration.power_save}"
        )
        # Make sure the motor is on at a comfortable level, preserving other flags.
        mouse.haptics.set_configuration(enabled=True, intensity=65)
        for waveform in (
            Waveform.SUBTLE_COLLISION,
            Waveform.DAMP_STATE_CHANGE,
            Waveform.HAPPY_ALERT,
            Waveform.COMPLETED,
            Waveform.KNOCK,
            Waveform.WHISPER_COLLISION,
        ):
            print(f"playing {waveform.name} (0x{int(waveform):02x})")
            mouse.haptics.play(waveform)
            time.sleep(0.7)


if __name__ == "__main__":
    main()
