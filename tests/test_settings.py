"""Tests for the settings and power_on_behavior methods of ElgatoMk2."""

from __future__ import annotations

import json
from typing import Any

import pytest

from elgato_mk2 import ElgatoError, ElgatoMk2, PowerOnBehavior, Settings

from .conftest import FakeWebSocket, load_fixture


async def test_settings(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test getting Elgato MK.2 settings."""
    responses.results["get.elgato.lights.settings"] = json.loads(load_fixture("lights-settings.json"))

    settings: Settings = await elgato.settings()
    assert settings.power_on_behavior is PowerOnBehavior.RESTORE_LAST
    assert settings.power_on_brightness == 20
    assert settings.power_on_temperature == 230


async def test_power_on_behavior(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test changing the power-on behavior, merging with current settings."""
    responses.results["get.elgato.lights.settings"] = json.loads(load_fixture("lights-settings.json"))
    responses.results["put.elgato.lights.settings"] = {}

    await elgato.power_on_behavior(behavior=PowerOnBehavior.RESTORE_LAST, brightness=55, temperature=250)

    sent = next(r for r in responses.sent if r["method"] == "put.elgato.lights.settings")
    assert sent["params"]["powerOnBehavior"] == 1
    assert sent["params"]["powerOnBrightness"] == 55
    assert sent["params"]["powerOnTemperature"] == 250


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({"brightness": 101}, "Brightness", id="brightness-too-high"),
        pytest.param({"brightness": -1}, "Brightness", id="brightness-negative"),
        pytest.param({"temperature": 100}, "temperature", id="temperature-too-low"),
        pytest.param({"temperature": 400}, "temperature", id="temperature-too-high"),
    ],
)
async def test_power_on_behavior_validates_input(
    elgato: ElgatoMk2, responses: FakeWebSocket, kwargs: dict[str, Any], match: str
) -> None:
    """Test that out-of-range power-on values are rejected before any call."""
    with pytest.raises(ElgatoError, match=match):
        await elgato.power_on_behavior(**kwargs)

    assert responses.sent == []
