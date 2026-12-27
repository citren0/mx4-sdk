"""Opt-in checks against a real MX Master 4.

Run on the Gentoo desktop with:

    MX4_HARDWARE=1 python -m pytest tests/test_hardware.py -v

These tests play haptic waveform 0x04 once and temporarily divert/restore the
gesture button and Sense Panel, so do not run them while a daemon is active.
"""

from __future__ import annotations

import os

import pytest

from mx4 import MX4, Waveform

pytestmark = pytest.mark.skipif(
    os.environ.get("MX4_HARDWARE") != "1",
    reason="set MX4_HARDWARE=1 on a machine with the mouse attached",
)


def test_real_mouse_identity_features_and_battery():
    with MX4.open() as mouse:
        assert mouse.is_mx_master_4()
        assert "mx master 4" in mouse.name().lower()
        assert mouse.device.has_feature(0x19B0)
        assert mouse.device.has_feature(0x19C0)
        assert mouse.device.has_feature(0x1B04)
        features = {entry.feature_id for entry in mouse.device.feature_table()}
        assert {0x19B0, 0x19C0, 0x1B04, 0x1004} <= features
        status = mouse.battery()
        assert 0 <= status.percent <= 100
        print(
            f"\n{mouse.name()} at {mouse.path} index {mouse.device_index:#04x}: {status.percent}% {status.charging_name}"
        )


def test_real_mouse_haptic_capabilities_config_and_play():
    with MX4.open() as mouse:
        caps = mouse.haptics.capabilities()
        assert caps.supports(Waveform.SUBTLE_COLLISION)
        assert caps.supports(Waveform.HAPPY_ALERT)
        config = mouse.haptics.configuration()
        print(
            f"\nhaptics: mask=0x{caps.waveform_mask:08x} ids={caps.advertised_ids} "
            f"enabled={config.enabled} intensity={config.intensity} flags=0x{config.flags:02x} "
            f"status={mouse.haptics.status().raw_status}"
        )
        mouse.haptics.play(Waveform.SUBTLE_COLLISION)


def test_real_mouse_control_table_and_reporting_round_trip():
    with MX4.open() as mouse:
        table = {info.cid: info for info in mouse.controls.list_controls()}
        assert 0x00C3 in table or 0x01A0 in table
        for cid in (0x00C3, 0x01A0):
            if cid not in table:
                continue
            info = table[cid]
            assert info.divertable
            before = mouse.controls.get_reporting(cid)
            try:
                readback = mouse.controls.divert(
                    cid, enabled=True, raw_xy=info.supports_raw_xy
                )
                assert readback.diverted
                if info.supports_raw_xy:
                    assert readback.raw_xy
            finally:
                restored = mouse.controls.restore(before)
                assert restored.diverted == before.diverted
                assert restored.raw_xy == before.raw_xy


def test_real_mouse_force_button_metadata():
    with MX4.open() as mouse:
        count = mouse.force.count()
        assert count >= 1
        info = mouse.force.info(0)
        assert info.minimum <= info.current <= info.maximum
        assert info.minimum <= info.default <= info.maximum
        print(
            f"\nforce button 0: current={info.current} range={info.minimum}..{info.maximum} default={info.default}"
        )
