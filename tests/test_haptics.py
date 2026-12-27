from __future__ import annotations

import pytest
from helpers import FakeFeatureDevice

from mx4.errors import UnsupportedResponse
from mx4.features.haptics import (
    FEATURE_ID,
    WAVEFORMS,
    HapticCapabilities,
    HapticConfig,
    HapticsFeature,
    Waveform,
    parse_waveform,
    waveform_name,
)

CAPS_PAYLOAD = bytes.fromhex("00 01 00 3c 08 00 7f ff")


def make_device():
    device = FakeFeatureDevice()
    return device, HapticsFeature(device)


def test_waveform_catalog_has_sixteen_unique_ids():
    assert len(WAVEFORMS) == 16
    assert [int(waveform) for waveform in WAVEFORMS] == list(range(15)) + [0x1B]
    assert waveform_name(Waveform.WHISPER_COLLISION) == "WHISPER_COLLISION"
    assert waveform_name(Waveform.HAPPY_ALERT) == "HAPPY_ALERT"
    assert Waveform.TICK is Waveform.SHARP_STATE_CHANGE
    assert int(Waveform.CLICK) == 0x02
    assert int(Waveform.NOTIFICATION) == 0x0E


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("happy_alert", Waveform.HAPPY_ALERT),
        ("HAPPY-ALERT", Waveform.HAPPY_ALERT),
        ("happy alert", Waveform.HAPPY_ALERT),
        ("0x05", Waveform.HAPPY_ALERT),
        ("5", Waveform.HAPPY_ALERT),
        (0x1B, Waveform.WHISPER_COLLISION),
        ("whisper collision", Waveform.WHISPER_COLLISION),
        ("tick", Waveform.SHARP_STATE_CHANGE),
        ("click", Waveform.SHARP_COLLISION),
        ("soft_click", Waveform.SUBTLE_COLLISION),
        ("buzz", Waveform.ANGRY_ALERT),
        ("notification", Waveform.RINGING),
        (Waveform.COMPLETED, Waveform.COMPLETED),
    ],
)
def test_parse_waveform_accepts_names_numbers_and_aliases(text, expected):
    assert parse_waveform(text) is expected


@pytest.mark.parametrize("value", ["nope", 15, 0x1A, 0x20, -1, "0x0f"])
def test_parse_waveform_rejects_unknown_values(value):
    with pytest.raises(ValueError):
        parse_waveform(value)


def test_capabilities_decodes_the_known_mx_master_4_mask():
    device, haptics = make_device()
    device.queue(FEATURE_ID, 0, CAPS_PAYLOAD, long=True)
    caps = haptics.capabilities()
    assert caps.raw[:8] == CAPS_PAYLOAD
    assert caps.unknown_prefix == bytes.fromhex("00 01 00 3c")
    assert caps.waveform_mask == 0x08007FFF
    assert caps.advertised_ids == tuple(range(15)) + (27,)
    assert len(caps.supported) == 16
    assert caps.supports(Waveform.HAPPY_ALERT)
    assert caps.supports(Waveform.WHISPER_COLLISION)
    assert not caps.supports(15)
    assert caps.supports(0)
    assert not caps.supports(32)
    assert not caps.supports(-1)


def test_capabilities_short_reply_is_treated_as_no_waveforms():
    caps = HapticCapabilities.from_payload(b"\x00\x01\x00")
    assert caps.waveform_mask == 0
    assert caps.advertised_ids == ()
    assert caps.supported == ()


def test_configuration_parses_flags_intensity_and_level_nibbles():
    config = HapticConfig.from_payload(bytes([0x82, 60, 0x34]))
    assert config.flags == 0x82
    assert config.enabled is False
    assert config.power_save is True
    assert config.intensity == 60
    assert config.level_step == 3
    assert config.level_count == 4


@pytest.mark.parametrize("payload", [b"\x01\x02", b"\x01\x65\x00"])
def test_configuration_rejects_short_payloads_and_intensity_above_100(payload):
    with pytest.raises(UnsupportedResponse):
        HapticConfig.from_payload(payload)


def test_set_configuration_preserves_unknown_flags_and_returns_the_device_state():
    device, haptics = make_device()
    device.queue(FEATURE_ID, 1, bytes([0x82, 60, 0x34]))
    device.queue(FEATURE_ID, 2, bytes([0x81, 70, 0x34]))
    applied = haptics.set_configuration(enabled=True, power_save=False, intensity=70)
    assert applied.flags == 0x81
    assert applied.enabled and not applied.power_save
    assert applied.intensity == 70
    assert device.calls[-1] == (FEATURE_ID, 2, bytes([0x81, 70, 0]), None)
    assert len(device.calls) == 2


def test_set_power_save_false_keeps_unnamed_bits():
    device, haptics = make_device()
    device.queue(FEATURE_ID, 1, bytes([0x82, 60, 0]))
    device.queue(FEATURE_ID, 2, bytes([0x80, 60, 0]))
    applied = haptics.set_configuration(power_save=False)
    assert device.calls[-1][2] == bytes([0x80, 60, 0])
    assert applied.flags == 0x80


def test_set_configuration_with_no_changes_only_reads():
    device, haptics = make_device()
    device.queue(FEATURE_ID, 1, bytes([0x01, 50, 0]))
    config = haptics.set_configuration()
    assert config.intensity == 50
    assert [call[1] for call in device.calls] == [1]


@pytest.mark.parametrize("intensity", [-1, 101, 1000])
def test_set_intensity_rejects_out_of_range_before_writing(intensity):
    device, haptics = make_device()
    device.queue(FEATURE_ID, 1, bytes([0x01, 50, 0]))
    with pytest.raises(ValueError):
        haptics.set_configuration(intensity=intensity)
    assert [call[1] for call in device.calls] == [1]


def test_enable_disable_set_intensity_helpers():
    device, haptics = make_device()
    device.queue(FEATURE_ID, 1, bytes([0x01, 50, 0]))
    device.queue(FEATURE_ID, 2, bytes([0x00, 50, 0]))
    disabled = haptics.disable()
    assert device.calls[-1][2] == bytes([0x00, 50, 0])
    assert not disabled.enabled
    device.queue(FEATURE_ID, 1, bytes([0x00, 50, 0]))
    device.queue(FEATURE_ID, 2, bytes([0x01, 50, 0]))
    enabled = haptics.enable()
    assert device.calls[-1][2] == bytes([0x01, 50, 0])
    assert enabled.enabled
    device.queue(FEATURE_ID, 1, bytes([0x01, 50, 0]))
    device.queue(FEATURE_ID, 2, bytes([0x01, 85, 0]))
    applied = haptics.set_intensity(85)
    assert applied.intensity == 85
    assert device.calls[-1][2] == bytes([0x01, 85, 0])


def test_status_ready_is_reply_byte_zero():
    device, haptics = make_device()
    device.queue(FEATURE_ID, 3, bytes([0, 0xFF, 0xFF]))
    ready = haptics.status()
    assert ready.ready and ready.raw_status == 0
    device.queue(FEATURE_ID, 3, bytes([2, 0, 0]))
    not_ready = haptics.status()
    assert not not_ready.ready and not_ready.raw_status == 2


def test_play_sends_waveform_id_and_supports_repeats():
    device, haptics = make_device()
    for _ in range(3):
        device.queue(FEATURE_ID, 4, bytes([5, 0, 0]))
    haptics.play("happy_alert", repeat=3, delay=0)
    assert [call[2] for call in device.calls] == [b"\x05", b"\x05", b"\x05"]
    assert all(call[1] == 4 for call in device.calls)


def test_play_accepts_the_advertised_0x1b_waveform():
    device, haptics = make_device()
    device.queue(FEATURE_ID, 4, bytes([0x1B, 0, 0]))
    played = haptics.play("whisper_collision")
    assert played is Waveform.WHISPER_COLLISION
    assert device.calls[-1][2] == b"\x1b"


def test_play_raw_allows_probing_unknown_future_ids():
    device, haptics = make_device()
    device.queue(FEATURE_ID, 4, bytes([0x1F, 0, 0]))
    haptics.play_id(0x1F)
    assert device.calls[-1][2] == b"\x1f"
    with pytest.raises(ValueError):
        haptics.play_id(256)


def test_play_rejects_empty_repeat_and_unknown_names():
    _, haptics = make_device()
    with pytest.raises(ValueError):
        haptics.play("happy_alert", repeat=0)
    with pytest.raises(ValueError):
        haptics.play("does_not_exist")
