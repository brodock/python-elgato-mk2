"""Tests for the info method of ElgatoMk2."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from .conftest import load_fixture

if TYPE_CHECKING:
    from elgato_mk2 import ElgatoMk2, Info

    from .conftest import FakeWebSocket


async def test_info(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test getting Elgato MK.2 device information."""
    responses.results["get.elgato.accessory-info"] = json.loads(load_fixture("accessory-info.json"))

    info: Info = await elgato.info()
    assert info.product_name == "Elgato Key Light Air MK.2"
    assert info.serial_number == "TEST0000000001"
    assert info.firmware_version == "1.1.8"


async def test_info_is_fetched_every_time(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that info() asks the device each time, so Wi-Fi data stays current."""
    result = json.loads(load_fixture("accessory-info.json"))
    responses.results["get.elgato.accessory-info"] = result
    first = await elgato.info()

    result["wifi-info"]["rssi"] = -70
    second = await elgato.info()

    assert first.wifi is not None
    assert first.wifi.rssi == -47
    assert second.wifi is not None
    assert second.wifi.rssi == -70
