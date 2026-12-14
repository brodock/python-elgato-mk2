"""Tests for the state and light methods of ElgatoMk2."""

from __future__ import annotations

import json
from typing import Any

import pytest

from elgato_mk2 import ElgatoError, ElgatoMk2, State

from .conftest import FakeWebSocket, load_fixture


async def test_state(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test getting Elgato MK.2 state."""
    responses.results["get.elgato.lights"] = json.loads(load_fixture("lights.json"))

    state: State = await elgato.state()
    assert state.on is True
    assert state.brightness == 38
    assert state.temperature == 344


@pytest.mark.parametrize(
    ("kwargs", "sent_light"),
    [
        pytest.param(
            {"on": True, "brightness": 100, "temperature": 275},
            {"on": 1, "brightness": 100, "temperature": 275},
            id="all-fields",
        ),
        pytest.param({"on": False}, {"on": 0}, id="off-only"),
        pytest.param({"brightness": 50}, {"brightness": 50}, id="brightness-only"),
        pytest.param({"temperature": 200}, {"temperature": 200}, id="temp-only"),
    ],
)
async def test_light_sends_only_given_fields(
    elgato: ElgatoMk2,
    responses: FakeWebSocket,
    kwargs: dict[str, Any],
    sent_light: dict[str, int],
) -> None:
    """Test that light() sends just the changed fields, without reading first."""
    responses.results["put.elgato.lights"] = {}

    await elgato.light(**kwargs)

    assert responses.sent == [
        {
            "jsonrpc": "2.0",
            "id": responses.sent[0]["id"],
            "method": "put.elgato.lights",
            "params": {"numberOfLights": 1, "lights": [sent_light]},
        }
    ]


async def test_light_without_fields_sends_nothing(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that light() with no fields doesn't contact the device."""
    await elgato.light()

    assert responses.sent == []


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({"brightness": 101}, "Brightness", id="brightness-too-high"),
        pytest.param({"brightness": -1}, "Brightness", id="brightness-negative"),
        pytest.param({"temperature": 100}, "temperature", id="temperature-too-low"),
        pytest.param({"temperature": 400}, "temperature", id="temperature-too-high"),
    ],
)
async def test_light_validates_input(elgato: ElgatoMk2, kwargs: dict[str, Any], match: str) -> None:
    """Test that out-of-range light() values are rejected before any call."""
    with pytest.raises(ElgatoError, match=match):
        await elgato.light(**kwargs)
