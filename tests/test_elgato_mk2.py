"""Tests for ElgatoMk2's core JSON-RPC/WebSocket behavior."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from elgato_mk2 import (
    ElgatoConnectionError,
    ElgatoError,
    ElgatoMk2,
    Info,
    Settings,
    State,
)

if TYPE_CHECKING:
    from .conftest import FakeWebSocket


async def test_error_reply_raises(elgato: ElgatoMk2) -> None:
    """Test that an unmocked/erroring RPC method raises ElgatoError."""
    with pytest.raises(ElgatoError):
        await elgato.state()


async def test_listen_requires_connect(elgato: ElgatoMk2) -> None:
    """Test that listen() without connect() first raises."""
    with pytest.raises(ElgatoError):
        await elgato.listen(callback=lambda _: None)


async def test_listen_dispatches_state_push(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that a pushed notification.elgato.lights reaches the callback."""
    await elgato.connect()
    assert elgato.connected is True

    received: list[State | Settings | Info] = []
    got_push = asyncio.Event()

    def on_push(update: State | Settings | Info) -> None:
        received.append(update)
        got_push.set()

    listen_task = asyncio.ensure_future(elgato.listen(callback=on_push))
    await asyncio.sleep(0)  # let listen() register its callback before pushing

    responses.push(
        {
            "jsonrpc": "2.0",
            "method": "notification.elgato.lights",
            "params": {"lights": [{"on": 1, "brightness": 10, "temperature": 200}]},
        }
    )
    await asyncio.wait_for(got_push.wait(), timeout=1)
    pushed = received[0]
    assert isinstance(pushed, State)
    assert pushed.brightness == 10

    await elgato.disconnect()
    with pytest.raises(ElgatoConnectionError):
        await listen_task


async def test_call_reuses_connection(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that sequential calls reuse the same connection, not one per call."""
    responses.results["get.elgato.lights"] = {
        "numberOfLights": 1,
        "lights": [{"on": 1, "brightness": 38, "temperature": 344}],
    }

    await elgato.state()
    ws_after_first_call = elgato._ws  # pylint: disable=protected-access
    await elgato.state()

    assert elgato._ws is ws_after_first_call  # pylint: disable=protected-access
