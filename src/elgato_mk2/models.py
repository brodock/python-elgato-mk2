"""Asynchronous Python client for Elgato Lights."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

from mashumaro import DataClassDictMixin, field_options
from mashumaro.config import BaseConfig
from mashumaro.types import SerializationStrategy


class IntegerIsBoolean(SerializationStrategy):
    """Boolean serialization strategy for integers."""

    def serialize(self, value: bool) -> int:  # noqa: FBT001
        """Serialize a boolean to an integer."""
        return int(value)

    def deserialize(self, value: int) -> bool:
        """Deserialize an integer to a boolean."""
        return bool(value)


class BaseModel(DataClassDictMixin):
    """Base model for all Elgato models."""

    # pylint: disable-next=too-few-public-methods
    class Config(BaseConfig):
        """Mashumaro configuration."""

        omit_none = True
        serialization_strategy = {bool: IntegerIsBoolean()}  # noqa: RUF012
        serialize_by_alias = True


@dataclass
class Wifi(BaseModel):
    """Object holding the Elgato device Wi-Fi information.

    This object holds wireless information about the Elgato device.

    Attributes
    ----------
        frequency: The frequency in MHz of the Wi-Fi network connected.
        rssi: The signal strength in dBm of the Wi-Fi network connected.
        ssid: The SSID of the Wi-Fi network the device is connected to.

    """

    frequency: int = field(metadata=field_options(alias="frequencyMHz"))
    rssi: int
    ssid: str


@dataclass
# pylint: disable-next=too-many-instance-attributes
class Info(BaseModel):
    """Object holding the Elgato Light device information.

    This object holds information about the Elgato Light.

    Attributes
    ----------
        display_name: Configured display name of the Elgato Light.
        features: List of features this devices exposes.
        firmware_build_number: An integer with the build number of the firmware.
        firmware_version: String containing the firmware version.
        hardware_board_type: An integer indicating the board revision.
        product_name: The product name.
        serial_number: Serial number of the Elgato Light.

    """

    features: list[str]
    firmware_build_number: int = field(metadata=field_options(alias="firmwareBuildNumber"))
    firmware_version: str = field(metadata=field_options(alias="firmwareVersion"))
    hardware_board_type: int = field(metadata=field_options(alias="hardwareBoardType"))
    product_name: str = field(metadata=field_options(alias="productName"))
    serial_number: str = field(metadata=field_options(alias="serialNumber"))
    display_name: str = field(default="Elgato Light", metadata=field_options(alias="displayName"))
    mac_address: str | None = field(default=None, metadata=field_options(alias="macAddress"))
    wifi: Wifi | None = field(default=None, metadata=field_options(alias="wifi-info"))


class PowerOnBehavior(IntEnum):
    """Enum for the power on behavior of the Elgato Light."""

    UNKNOWN = 0
    RESTORE_LAST = 1
    USE_DEFAULTS = 2


@dataclass
# pylint: disable-next=too-many-instance-attributes
class Settings(BaseModel):
    """Object holding the Elgato Light device settings.

    This object holds information about the Elgato Light settings.

    Attributes
    ----------
        color_change_duration: Transition time of color changes in milliseconds.
        power_on_behavior: 1 = Restore last, 2 = Use defaults.
        power_on_brightness: The brightness used as default.
        power_on_temperature: The temperature level used as default.
        switch_off_duration: Turn off transition time in milliseconds.
        switch_on_duration: Turn on transition time in milliseconds.

    """

    color_change_duration: int = field(metadata=field_options(alias="colorChangeDurationMs"))
    power_on_behavior: PowerOnBehavior = field(metadata=field_options(alias="powerOnBehavior"))
    power_on_brightness: int = field(metadata=field_options(alias="powerOnBrightness"))
    switch_off_duration: int = field(metadata=field_options(alias="switchOffDurationMs"))
    switch_on_duration: int = field(metadata=field_options(alias="switchOnDurationMs"))
    power_on_temperature: int | None = field(default=None, metadata=field_options(alias="powerOnTemperature"))


@dataclass
class State(BaseModel):
    """Object holding the Elgato Light state.

    Represents a visible state of an Elgato Light.

    Attributes
    ----------
        on: A boolean indicating if the light is on or off.
        brightness: An integer between 0 and 100, representing the brightness.
        temperature: An integer representing the color temperature in mireds.

    """

    on: bool
    brightness: int
    temperature: int | None = field(default=None)
