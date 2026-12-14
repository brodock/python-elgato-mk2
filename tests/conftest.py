"""Common fixtures and helpers for Elgato MK.2 tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp import WSMsgType

from elgato_mk2 import ElgatoMk2

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    """Load a fixture file by name."""
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


class FakeWebSocket:
    """A fake WebSocket JSON-RPC peer, backing a persistent connection.

    Answers `_call()` requests from a `results` mapping of method name to
    result payload, and lets tests queue unsolicited notifications for
    `listen()` via `push()`. Uses a real asyncio.Queue and blocks on it -
    matching real WebSocket behavior, where "no message yet" is not the
    same as "connection closed" - since ElgatoMk2's reader task now runs
    for the whole lifetime of the connection, not just one request.
    """

    def __init__(self) -> None:
        """Initialize the fake WebSocket with no canned results yet."""
        self.sent: list[dict[str, Any]] = []
        self.results: dict[str, Any] = {}
        self.closed = False
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    def push(self, notification: dict[str, Any]) -> None:
        """Queue an unsolicited notification for the next `listen()` read."""
        self._queue.put_nowait(notification)

    def push_message(self, message: Any) -> None:
        """Queue a raw pre-built message (e.g. a non-TEXT control frame)."""
        self._queue.put_nowait(message)

    async def send_str(self, data: str) -> None:
        """Record the request and queue a canned reply."""
        request = json.loads(data)
        self.sent.append(request)
        method = request["method"]
        if method in self.results:
            reply = {
                "jsonrpc": "2.0",
                "id": request["id"],
                "result": self.results[method],
            }
        else:
            reply = {
                "jsonrpc": "2.0",
                "id": request["id"],
                "error": {"code": -32601, "message": "not mocked"},
            }
        self._queue.put_nowait(reply)

    def __aiter__(self) -> FakeWebSocket:
        """Return self as the async iterator."""
        return self

    async def __anext__(self) -> Any:
        """Return the next queued message, blocking until one is available."""
        item = await self._queue.get()
        if item is None:
            raise StopAsyncIteration
        if isinstance(item, dict):
            return MagicMock(type=WSMsgType.TEXT, data=json.dumps(item))
        return item

    async def close(self) -> None:
        """Mark the fake socket closed and end any in-progress iteration."""
        self.closed = True
        self._queue.put_nowait(None)


class FakeWSConnect:
    """Mimics aiohttp's ws_connect(): both awaitable and an async context manager."""

    def __init__(self, ws: FakeWebSocket) -> None:
        """Wrap the fake WebSocket to hand back on await/enter."""
        self._ws = ws

    def __await__(self) -> Any:
        """Support `await session.ws_connect(...)`."""

        async def _get() -> FakeWebSocket:
            return self._ws

        return _get().__await__()

    async def __aenter__(self) -> FakeWebSocket:
        """Support `async with session.ws_connect(...) as ws`."""
        return self._ws

    async def __aexit__(self, *_exc_info: object) -> None:
        """No cleanup needed - the fake socket outlives the context."""
        return


@pytest.fixture
def responses() -> FakeWebSocket:
    """Yield a fake WebSocket that answers JSON-RPC calls made by `elgato`."""
    return FakeWebSocket()


@pytest.fixture
async def elgato(  # pylint: disable=redefined-outer-name
    monkeypatch: pytest.MonkeyPatch, responses: FakeWebSocket
) -> AsyncGenerator[ElgatoMk2]:
    """Yield an ElgatoMk2 client whose WebSocket is replaced by `responses`.

    Skips real TLS/cert-file handling entirely - that's exercised by hand
    against real hardware, not worth faking out here.
    """
    monkeypatch.setattr(ElgatoMk2, "_get_ssl_context", AsyncMock(return_value=None))
    async with aiohttp.ClientSession() as session:
        monkeypatch.setattr(session, "ws_connect", MagicMock(return_value=FakeWSConnect(responses)))
        client = ElgatoMk2("example.com", client_cert="cert.pem", client_key="key.pem", session=session)
        yield client
        await client.close()
