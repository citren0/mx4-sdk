"""High-level MX Master 4 facade."""

from __future__ import annotations

from typing import Self

from .device import HIDPPDevice, open_device
from .errors import MX4Error
from .features.controls import ControlsFeature
from .features.device_info import (
    BatteryStatus,
    DeviceInformationFeature,
    DeviceNameFeature,
    UnifiedBatteryFeature,
)
from .features.force_sensing import ForceSensingFeature
from .features.haptics import HapticsFeature
from .protocol import DEFAULT_SOFTWARE_ID, MX_MASTER_4_WPID


class MX4:
    """One MX Master 4 (or compatible HID++ mouse) and its typed features."""

    REQUIRED_FEATURE = 0x19B0

    def __init__(self, device: HIDPPDevice) -> None:
        self.device = device
        self.haptics = HapticsFeature(device)
        self.controls = ControlsFeature(device)
        self.force = ForceSensingFeature(device)
        self.device_information = DeviceInformationFeature(device)
        self.device_name = DeviceNameFeature(device)
        self.battery_feature = UnifiedBatteryFeature(device)

    @classmethod
    def open(
        cls,
        path: str = "auto",
        device_index: int | None = None,
        *,
        software_id: int = DEFAULT_SOFTWARE_ID,
        timeout: float = 1.5,
    ) -> MX4:
        """Find and open the mouse.

        ``device_index=None`` tries direct Bluetooth (0xFF) and then receiver
        slots 1..6. The default software ID matches the daemon's default.
        """
        device = open_device(
            path,
            device_index,
            required_feature=cls.REQUIRED_FEATURE,
            software_id=software_id,
            timeout=timeout,
        )
        return cls(device)

    @property
    def path(self) -> str:
        return self.device.path

    @property
    def device_index(self) -> int:
        return self.device.device_index

    def close(self) -> None:
        self.device.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"<MX4 {self.path} index={self.device_index:#04x}>"

    # -- convenience wrappers ---------------------------------------------

    def name(self) -> str:
        try:
            return self.device_name.name()
        except (MX4Error, OSError, ValueError):
            return "Logitech MX Master 4"

    def battery(self) -> BatteryStatus:
        return self.battery_feature.status()

    def model_id(self) -> int:
        try:
            return self.device_information.info().primary_model_id
        except (MX4Error, OSError, ValueError):
            return MX_MASTER_4_WPID

    def is_mx_master_4(self) -> bool:
        if self.model_id() == MX_MASTER_4_WPID:
            return True
        return "mx master 4" in self.name().lower()
