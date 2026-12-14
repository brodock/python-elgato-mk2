"""Tests for ElgatoMk2's connection lifecycle and error handling."""

from __future__ import annotations

import asyncio
import gc
import ssl
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientConnectorError, ClientError, ClientOSError, ServerDisconnectedError, WSMsgType

from elgato_mk2 import (
    ElgatoAuthenticationError,
    ElgatoConnectionError,
    ElgatoMk2,
    Info,
    Settings,
)
from elgato_mk2 import mk2 as mk2_module

from .conftest import FakeWebSocket, FakeWSConnect


async def test_connect_wraps_connection_error(elgato: ElgatoMk2, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that a failed WebSocket upgrade raises ElgatoConnectionError."""

    def _raise(*_args: object, **_kwargs: object) -> None:
        boom = "boom"
        raise ClientError(boom)

    monkeypatch.setattr(elgato.session, "ws_connect", _raise)
    with pytest.raises(ElgatoConnectionError):
        await elgato.connect()


def _reset_during_upgrade() -> ClientOSError:
    """Return the error aiohttp raises for a reset during the WebSocket upgrade."""
    error = ClientOSError(54, "Connection reset by peer")
    error.__cause__ = ConnectionResetError(54, "Connection reset by peer")
    return error


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ssl.SSLError(), ElgatoAuthenticationError),
        (ServerDisconnectedError(), ElgatoAuthenticationError),
        (ClientConnectorError(MagicMock(), ConnectionResetError()), ElgatoAuthenticationError),
        (_reset_during_upgrade(), ElgatoAuthenticationError),
        (ClientConnectorError(MagicMock(), ConnectionRefusedError()), ElgatoConnectionError),
    ],
    ids=["unusable", "rejected_disconnect", "rejected_handshake", "rejected_upgrade", "offline"],
)
async def test_connect_tells_certificate_errors_apart(
    elgato: ElgatoMk2,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected: type[ElgatoConnectionError],
) -> None:
    """Test that a rejected or unusable certificate raises ElgatoAuthenticationError."""
    monkeypatch.setattr(elgato.session, "ws_connect", MagicMock(side_effect=error))
    with pytest.raises(ElgatoConnectionError) as exc_info:
        await elgato.connect()
    assert exc_info.type is expected


async def test_connect_creates_session_when_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that connect() creates its own session when none is given."""
    monkeypatch.setattr(ElgatoMk2, "_get_ssl_context", AsyncMock(return_value=None))
    fake_session = MagicMock()
    fake_session.ws_connect = MagicMock(return_value=FakeWSConnect(FakeWebSocket()))
    monkeypatch.setattr(mk2_module, "ClientSession", MagicMock(return_value=fake_session))

    client = ElgatoMk2("example.com", client_cert="c", client_key="k")
    await client.connect()

    assert client.session is fake_session
    assert client._close_session is True  # pylint: disable=protected-access

    await client.disconnect()


async def test_connect_enables_heartbeat(elgato: ElgatoMk2, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that the WebSocket is opened with the configured heartbeat."""
    ws_connect = MagicMock(return_value=FakeWSConnect(FakeWebSocket()))
    monkeypatch.setattr(elgato.session, "ws_connect", ws_connect)
    elgato.heartbeat = 3

    await elgato.connect()

    assert ws_connect.call_args.kwargs["heartbeat"] == 3


async def test_concurrent_connect_opens_one_socket(elgato: ElgatoMk2, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that racing connect() calls share a single WebSocket."""
    opened: list[FakeWebSocket] = []

    async def _slow_connect(*_args: object, **_kwargs: object) -> FakeWebSocket:
        await asyncio.sleep(0.01)
        opened.append(FakeWebSocket())
        return opened[-1]

    monkeypatch.setattr(elgato.session, "ws_connect", _slow_connect)
    await asyncio.gather(elgato.connect(), elgato.connect())

    assert len(opened) == 1


async def test_disconnect_keeps_socket_opened_meanwhile(elgato: ElgatoMk2, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that a reconnect during a slow close() isn't undone by disconnect()."""
    first, second = FakeWebSocket(), FakeWebSocket()
    monkeypatch.setattr(
        elgato.session,
        "ws_connect",
        MagicMock(side_effect=[FakeWSConnect(first), FakeWSConnect(second)]),
    )
    await elgato.connect()

    closing = asyncio.Event()
    release = asyncio.Event()
    real_close = first.close

    async def _slow_close() -> None:
        await real_close()
        closing.set()
        await release.wait()

    monkeypatch.setattr(first, "close", _slow_close)
    disconnect_task = asyncio.ensure_future(elgato.disconnect())
    await closing.wait()
    await elgato.connect()
    release.set()
    await asyncio.wait_for(disconnect_task, timeout=1)

    assert elgato._ws is second  # pylint: disable=protected-access
    assert elgato.connected is True


async def test_reconnect_does_not_log_unretrieved_error(
    elgato: ElgatoMk2, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a drop with nobody in listen() doesn't log 'never retrieved'."""
    first, second = FakeWebSocket(), FakeWebSocket()
    second.results["get.elgato.lights"] = LIGHTS_RESULT
    monkeypatch.setattr(
        elgato.session,
        "ws_connect",
        MagicMock(side_effect=[FakeWSConnect(first), FakeWSConnect(second)]),
    )
    await elgato.connect()
    await first.close()
    await asyncio.sleep(0.01)

    await elgato.state()
    gc.collect()

    assert "never retrieved" not in caplog.text


async def test_close_fails_each_pending_call_separately(
    elgato: ElgatoMk2, responses: FakeWebSocket, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that a drop gives each waiting call its own exception instance."""

    async def _swallow(_data: str) -> None:
        return

    monkeypatch.setattr(responses, "send_str", _swallow)
    calls = [asyncio.ensure_future(elgato.state()) for _ in range(2)]
    await asyncio.sleep(0.01)
    await responses.close()

    errors = await asyncio.gather(*calls, return_exceptions=True)

    assert all(isinstance(e, ElgatoConnectionError) for e in errors)
    assert errors[0] is not errors[1]


async def test_call_times_out(elgato: ElgatoMk2, responses: FakeWebSocket, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that a request nobody replies to raises after request_timeout."""
    elgato.request_timeout = 0

    async def _swallow(_data: str) -> None:
        return

    monkeypatch.setattr(responses, "send_str", _swallow)
    with pytest.raises(ElgatoConnectionError):
        await elgato.state()


async def test_call_wraps_communication_error(
    elgato: ElgatoMk2, responses: FakeWebSocket, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that a transport error while sending raises ElgatoConnectionError."""

    async def _raise(_data: str) -> None:
        boom = "boom"
        raise ClientError(boom)

    monkeypatch.setattr(responses, "send_str", _raise)
    with pytest.raises(ElgatoConnectionError):
        await elgato.state()


async def test_reader_skips_non_text_and_stale_replies(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that control frames and replies for unknown ids are ignored."""
    await elgato.connect()
    responses.push_message(MagicMock(type=WSMsgType.PING, data=b""))
    responses.push({"jsonrpc": "2.0", "id": "not-pending", "result": {}})
    responses.results["get.elgato.lights"] = {
        "numberOfLights": 1,
        "lights": [{"on": 1, "brightness": 1, "temperature": 200}],
    }

    state = await elgato.state()

    assert state.brightness == 1


LIGHTS_RESULT = {
    "numberOfLights": 1,
    "lights": [{"on": 1, "brightness": 7, "temperature": 200}],
}


@pytest.mark.parametrize(
    "data",
    [
        pytest.param("not json", id="invalid-json"),
        pytest.param("[]", id="not-an-object"),
        pytest.param(
            '{"method": "notification.elgato.lights", "params": {}}',
            id="bad-notification-shape",
        ),
    ],
)
async def test_reader_survives_bad_message(elgato: ElgatoMk2, responses: FakeWebSocket, data: str) -> None:
    """Test that a malformed frame is skipped and the connection keeps working."""
    await elgato.connect()
    responses.push_message(MagicMock(type=WSMsgType.TEXT, data=data))
    responses.results["get.elgato.lights"] = LIGHTS_RESULT

    state = await elgato.state()

    assert state.brightness == 7


@pytest.mark.parametrize(
    "reply_id",
    [
        pytest.param(None, id="jsonrpc-null"),
        pytest.param("unknown", id="firmware-unknown"),
    ],
)
async def test_reader_logs_unmatched_error_reply(
    elgato: ElgatoMk2,
    responses: FakeWebSocket,
    caplog: pytest.LogCaptureFixture,
    reply_id: str | None,
) -> None:
    """Test that an error reply matching no pending call is logged, not dropped."""
    await elgato.connect()
    responses.push(
        {
            "jsonrpc": "2.0",
            "id": reply_id,
            "error": {"code": -32700, "message": "Parse error"},
        }
    )
    responses.results["get.elgato.lights"] = LIGHTS_RESULT

    state = await elgato.state()

    assert state.brightness == 7
    assert "Parse error" in caplog.text


async def test_reader_survives_callback_error(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that a raising listen() callback doesn't end the connection."""
    await elgato.connect()
    got_push = asyncio.Event()

    def on_push(_update: object) -> None:
        got_push.set()
        boom = "boom"
        raise RuntimeError(boom)

    listen_task = asyncio.ensure_future(elgato.listen(callback=on_push))
    await asyncio.sleep(0)
    responses.push(
        {
            "jsonrpc": "2.0",
            "method": "notification.elgato.lights",
            "params": LIGHTS_RESULT,
        }
    )
    await asyncio.wait_for(got_push.wait(), timeout=1)
    responses.results["get.elgato.lights"] = LIGHTS_RESULT

    state = await elgato.state()

    assert state.brightness == 7
    assert not listen_task.done()
    await elgato.disconnect()
    with pytest.raises(ElgatoConnectionError):
        await listen_task


async def test_dispatch_notification_ignored_without_listener(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that a push before listen() is registered doesn't crash."""
    await elgato.connect()
    responses.push(
        {
            "jsonrpc": "2.0",
            "method": "notification.elgato.lights",
            "params": {"lights": [{"on": 1, "brightness": 5, "temperature": 200}]},
        }
    )
    await asyncio.sleep(0)
    assert elgato.listening is False
    assert elgato.connected is True


async def test_dispatch_notification_missing_params_ignored(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that a notification without params is ignored, not a crash."""
    await elgato.connect()
    responses.push({"jsonrpc": "2.0", "method": "notification.elgato.lights"})
    await asyncio.sleep(0)
    assert elgato.connected is True


async def test_dispatch_notification_unknown_method_ignored(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that an unrecognized notification method is ignored."""
    await elgato.connect()
    responses.push(
        {
            "jsonrpc": "2.0",
            "method": "notification.elgato.something-else",
            "params": {},
        }
    )
    await asyncio.sleep(0)
    assert elgato.connected is True


async def test_listen_dispatches_settings_and_info_push(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that settings and accessory-info pushes also reach the callback."""
    await elgato.connect()
    received: list[object] = []
    got_two = asyncio.Event()

    def on_push(update: object) -> None:
        received.append(update)
        if len(received) == 2:
            got_two.set()

    listen_task = asyncio.ensure_future(elgato.listen(callback=on_push))
    await asyncio.sleep(0)

    responses.push(
        {
            "jsonrpc": "2.0",
            "method": "notification.elgato.lights.settings",
            "params": {
                "powerOnBehavior": 1,
                "powerOnBrightness": 20,
                "switchOnDurationMs": 100,
                "switchOffDurationMs": 300,
                "colorChangeDurationMs": 100,
            },
        }
    )
    responses.push(
        {
            "jsonrpc": "2.0",
            "method": "notification.elgato.accessory-info",
            "params": {
                "productName": "Elgato Key Light Air MK.2",
                "hardwareBoardType": 214,
                "firmwareBuildNumber": 148,
                "firmwareVersion": "1.1.8",
                "serialNumber": "TEST123",
                "features": ["lights"],
            },
        }
    )
    await asyncio.wait_for(got_two.wait(), timeout=1)

    assert isinstance(received[0], Settings)
    assert isinstance(received[1], Info)

    await elgato.disconnect()
    with pytest.raises(ElgatoConnectionError):
        await listen_task


async def test_cancelling_listen_keeps_connection(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test that cancelling listen() leaves the shared connection usable."""
    await elgato.connect()
    listen_task = asyncio.ensure_future(elgato.listen(callback=lambda _: None))
    await asyncio.sleep(0)

    listen_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await listen_task

    assert elgato.listening is False
    responses.results["get.elgato.lights"] = LIGHTS_RESULT
    state = await elgato.state()
    assert state.brightness == 7
    await elgato.disconnect()


async def test_context_manager(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test using ElgatoMk2 as an async context manager."""
    responses.results["get.elgato.lights"] = {
        "numberOfLights": 1,
        "lights": [{"on": 1, "brightness": 1, "temperature": 200}],
    }
    async with elgato as client:
        assert client is elgato
        await client.state()


async def test_close_releases_self_created_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that close() closes its own session and connect() then makes a new one."""
    monkeypatch.setattr(ElgatoMk2, "_get_ssl_context", AsyncMock(return_value=None))
    sessions = [MagicMock(close=AsyncMock()), MagicMock(close=AsyncMock())]
    for session in sessions:
        session.ws_connect = MagicMock(return_value=FakeWSConnect(FakeWebSocket()))
    monkeypatch.setattr(mk2_module, "ClientSession", MagicMock(side_effect=sessions))

    client = ElgatoMk2("example.com", client_cert="c", client_key="k")
    await client.connect()
    await client.close()

    sessions[0].close.assert_awaited_once()
    assert client.session is None

    await client.connect()
    assert client.session is sessions[1]
    await client.close()


async def test_close_keeps_caller_session_open(elgato: ElgatoMk2) -> None:
    """Test that close() leaves a session passed in by the caller open."""
    session = elgato.session
    await elgato.close()

    assert elgato.session is session
    assert session is not None
    assert not session.closed


def test_internal_state_is_private() -> None:
    """Test that internal fields aren't constructor args or in repr()."""
    client = ElgatoMk2("example.com", client_cert="c", client_key="k")

    assert "_pending" not in repr(client)
    assert {client}  # hashable: compared by identity, not field by field
    internal: dict[str, Any] = {"_ws": None}
    with pytest.raises(TypeError):
        ElgatoMk2("example.com", client_cert="c", client_key="k", **internal)  # pylint: disable=unexpected-keyword-arg
