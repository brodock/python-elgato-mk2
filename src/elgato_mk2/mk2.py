"""Asynchronous Python client for the Elgato Key Light Air MK.2.

The MK.2 dropped the REST API used by every other Elgato Light in favor of
mTLS-only JSON-RPC 2.0 over a WebSocket upgrade on port 9123. This client is
intentionally separate from `Elgato` (REST): the two protocols share nothing
below the model layer, and only a handful of RPC methods are confirmed to
exist on the device (see MK2 protocol notes).

The device firmware crashes and reboots if a JSON-RPC request is sent with a
numeric `id` - `id` must always be a JSON string.

The connection is kept open and reused across calls: opening a fresh mTLS
WebSocket per request (as earlier versions of this client did) adds a full
TLS+cert handshake to every single command, which is very noticeable on a
"turn on"/"set brightness" action. A single background reader task routes
replies back to the `_call()` that's waiting for them (matched by id) and
dispatches unsolicited notifications to `listen()`'s callback (matched by
method) - both flows share the one socket safely.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import ssl
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Self

from aiohttp import (
    ClientConnectorError,
    ClientError,
    ClientOSError,
    ClientSession,
    ClientSSLError,
    ClientWebSocketResponse,
    ServerDisconnectedError,
    WSMsgType,
)
from yarl import URL

from .exceptions import ElgatoAuthenticationError, ElgatoConnectionError, ElgatoError
from .models import Info, PowerOnBehavior, Settings, State

if TYPE_CHECKING:
    from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)


def _validate(brightness: int | None, temperature: int | None) -> None:
    """Reject brightness or color temperature values the light can't show."""
    if brightness is not None and not 0 <= brightness <= 100:
        msg = "Brightness not between 0 and 100"
        raise ElgatoError(msg)
    if temperature is not None and not 143 <= temperature <= 344:
        msg = "Color temperature out of range"
        raise ElgatoError(msg)


def _is_certificate_error(exception: BaseException) -> bool:
    """Return if a failed connect points at the client certificate.

    The light gives no reason when it rejects a certificate: it drops the
    connection, which shows as a reset during the TLS handshake or the
    WebSocket upgrade, or as a server disconnect. A light that is off or
    unreachable refuses or times out instead.
    """
    if isinstance(exception, (ssl.SSLError, ClientSSLError, ServerDisconnectedError)):
        return True
    if isinstance(exception, ClientConnectorError):
        return isinstance(exception.os_error, ConnectionResetError)
    return isinstance(exception, ClientOSError) and isinstance(exception.__cause__, ConnectionResetError)


@dataclass(eq=False)
class ElgatoMk2:
    """Client for an Elgato Key Light Air MK.2, over mTLS WebSocket JSON-RPC."""

    host: str
    client_cert: str
    client_key: str
    port: int = 9123
    request_timeout: int = 8
    session: ClientSession | None = None
    # Seconds between WebSocket pings. A missing pong (within half of this)
    # closes the connection, so a light that lost power or Wi-Fi is noticed
    # instead of looking connected forever.
    heartbeat: float = 10

    # Internal state: not constructor arguments and not part of repr().
    _close_session: bool = field(default=False, init=False, repr=False)
    _ssl_context: ssl.SSLContext | None = field(default=None, init=False, repr=False)
    _ws: ClientWebSocketResponse | None = field(default=None, init=False, repr=False)
    _reader_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _pending: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict, init=False, repr=False)
    _next_id: int = field(default=0, init=False, repr=False)
    _connect_lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)
    _push_callback: Callable[[State | Settings | Info], None] | None = field(default=None, init=False, repr=False)

    async def _get_ssl_context(self) -> ssl.SSLContext:  # pragma: no cover
        """Build (and cache) the client-cert SSL context.

        Loading a cert chain touches the filesystem, so it's built once in
        an executor rather than blocking the event loop on every call.
        Exercised against real hardware, not worth faking real TLS/cert
        loading out in unit tests - see tests/conftest.py.
        """
        if self._ssl_context is None:

            def _build() -> ssl.SSLContext:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                ctx.load_cert_chain(certfile=self.client_cert, keyfile=self.client_key)
                return ctx

            loop = asyncio.get_running_loop()
            self._ssl_context = await loop.run_in_executor(None, _build)
        return self._ssl_context

    @property
    def connected(self) -> bool:
        """Return if a WebSocket connection is currently open."""
        return self._ws is not None and not self._ws.closed

    @property
    def listening(self) -> bool:
        """Return if `listen()` is actively dispatching pushed notifications."""
        return self._push_callback is not None

    async def connect(self) -> None:
        """Open the persistent WebSocket connection. No-op if already open.

        Serialized so concurrent callers share one socket instead of each
        opening their own and leaking all but the last.
        """
        async with self._connect_lock:
            if self.connected:
                return

            if self.session is None:
                self.session = ClientSession()
                self._close_session = True

            url = URL.build(scheme="wss", host=self.host, port=self.port, path="/")
            try:
                ssl_context = await self._get_ssl_context()
                self._ws = await self.session.ws_connect(url, ssl=ssl_context, heartbeat=self.heartbeat)
            except (ClientError, socket.gaierror, ssl.SSLError) as exception:
                if _is_certificate_error(exception):
                    msg = "Elgato Light device rejected the client certificate, or it is unusable"
                    raise ElgatoAuthenticationError(msg) from exception
                msg = "Error occurred while connecting to Elgato Light device"
                raise ElgatoConnectionError(msg) from exception

            self._reader_task = asyncio.create_task(self._reader(self._ws))
            # The reader always ends by raising. Mark that as seen, so a drop
            # while nobody is in listen() doesn't log "never retrieved".
            self._reader_task.add_done_callback(lambda task: task.cancelled() or task.exception())

    async def _reader(self, ws: ClientWebSocketResponse) -> None:
        """Read frames until the connection closes, dispatching each one.

        Takes `ws` explicitly rather than reading `self._ws`: the task may
        not get its first turn to run until after `disconnect()` has
        already cleared `self._ws`, if `connect()` is followed immediately
        by `disconnect()` with no intervening `await`.

        A reply (has `id`) resolves the matching pending `_call()` future.
        A notification (has `method`, no `id`) is handed to the `listen()`
        callback, if one is registered.
        """
        closed_msg = "Connection to the Elgato Light device closed"
        try:
            async for message in ws:
                if message.type is not WSMsgType.TEXT:
                    continue

                # A bad frame or a failing callback must not end the reader:
                # the socket would stay open with nothing routing replies.
                try:
                    data = json.loads(message.data)
                    msg_id = data.get("id")
                    future = self._pending.get(msg_id)
                    if future is not None:
                        if not future.done():
                            future.set_result(data)
                    elif "error" in data:
                        # No call to hand this to: the request couldn't be
                        # parsed (JSON-RPC sends a null id, this firmware
                        # sends "unknown"), or its call already gave up.
                        _LOGGER.error(
                            "Elgato Light device rejected a request: %s",
                            data["error"],
                        )
                    elif msg_id is None:
                        self._dispatch_notification(data)
                except Exception:  # pylint: disable=broad-exception-caught
                    _LOGGER.exception(
                        "Ignoring bad message from Elgato Light device: %s",
                        message.data,
                    )
        finally:
            # One exception per waiter: a shared instance collects every
            # raiser's frames in its traceback, mixing unrelated call stacks.
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ElgatoConnectionError(closed_msg))
            self._pending.clear()
        raise ElgatoConnectionError(closed_msg)

    def _dispatch_notification(self, notification: dict[str, Any]) -> None:
        """Parse a pushed notification and hand it to the `listen()` callback."""
        method = notification.get("method")
        params = notification.get("params")
        if params is None:
            return

        if method == "notification.elgato.accessory-info":
            update: State | Settings | Info = Info.from_dict(params)
        elif method == "notification.elgato.lights":
            update = State.from_dict(params["lights"][0])
        elif method == "notification.elgato.lights.settings":
            update = Settings.from_dict(params)
        else:
            return

        if self._push_callback is not None:
            self._push_callback(update)

    async def _call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Send a JSON-RPC request over the shared connection and await its reply."""
        self._next_id += 1
        req_id = str(self._next_id)
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            request["params"] = params

        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = future
        try:
            async with asyncio.timeout(self.request_timeout):
                await self.connect()
                assert self._ws is not None  # noqa: S101
                await self._ws.send_str(json.dumps(request))
                reply = await future
        except TimeoutError as exception:
            msg = "Timeout occurred while communicating with Elgato Light device"
            raise ElgatoConnectionError(msg) from exception
        except (ClientError, socket.gaierror, ssl.SSLError) as exception:
            msg = "Error occurred while communicating with Elgato Light device"
            raise ElgatoConnectionError(msg) from exception
        finally:
            self._pending.pop(req_id, None)

        if "error" in reply:
            msg = f"{method}: {reply['error']}"
            raise ElgatoError(msg)
        return reply["result"]

    async def state(self) -> State:
        """Get the current state of the light."""
        result = await self._call("get.elgato.lights")
        return State.from_dict(result["lights"][0])

    async def light(
        self,
        *,
        on: bool | None = None,
        brightness: int | None = None,
        temperature: int | None = None,
    ) -> None:
        """Change state of the light.

        Only the given fields are sent; the device keeps the others. The
        firmware reboots if `numberOfLights` is missing, so it's always sent.
        """
        _validate(brightness, temperature)

        light_state: dict[str, int] = {}
        if on is not None:
            light_state["on"] = int(on)
        if brightness is not None:
            light_state["brightness"] = brightness
        if temperature is not None:
            light_state["temperature"] = temperature
        if not light_state:
            return

        await self._call(
            "put.elgato.lights",
            params={"numberOfLights": 1, "lights": [light_state]},
        )

    async def settings(self) -> Settings:
        """Get device settings."""
        result = await self._call("get.elgato.lights.settings")
        return Settings.from_dict(result)

    async def power_on_behavior(
        self,
        *,
        behavior: PowerOnBehavior | None = None,
        brightness: int | None = None,
        temperature: int | None = None,
    ) -> None:
        """Change the power-on behavior of the light.

        `put.elgato.lights.settings` takes the same shape `get` returns, so
        the current settings are fetched, merged with the given fields, and
        sent back in full - same pattern as `light()`.
        """
        _validate(brightness, temperature)

        current = await self._call("get.elgato.lights.settings")
        if behavior is not None:
            current["powerOnBehavior"] = int(behavior)
        if brightness is not None:
            current["powerOnBrightness"] = brightness
        if temperature is not None:
            current["powerOnTemperature"] = temperature

        await self._call("put.elgato.lights.settings", params=current)

    async def identify(self) -> None:
        """Identify this Elgato Light device by making it blink."""
        await self._call("post.elgato.identify")

    async def restart(self) -> None:
        """Restart the Elgato Light device."""
        await self._call("post.elgato.restart")

    async def info(self) -> Info:
        """Get device information, including current Wi-Fi signal."""
        result = await self._call("get.elgato.accessory-info")
        return Info.from_dict(result)

    async def listen(self, callback: Callable[[State | Settings | Info], None]) -> None:
        """Dispatch pushed notifications to `callback` until disconnected.

        Requires `connect()` to have been called first - shares that same
        connection with any concurrent `_call()`s rather than opening a
        second one. Cancelling `listen()` stops only the callbacks; the
        connection stays open for other calls.
        """
        if self._reader_task is None:
            msg = "Not connected, call connect() first"
            raise ElgatoError(msg)

        self._push_callback = callback
        try:
            # Shielded: cancelling an awaiting task cancels what it awaits,
            # which would kill the reader every other call depends on.
            await asyncio.shield(self._reader_task)
        finally:
            self._push_callback = None

    async def disconnect(self) -> None:
        """Close the persistent WebSocket connection opened by `connect()`.

        Closes the socket first so the reader task's loop ends on its own
        (same as a real disconnect) rather than being cancelled out from
        under `listen()`, which is likely awaiting that same task.

        Detaches both before awaiting: `close()` can wait for the device's
        close reply, and a concurrent `connect()` may install a new socket
        and reader meanwhile, which must not be cleared or awaited here.
        """
        ws, self._ws = self._ws, None
        reader_task, self._reader_task = self._reader_task, None
        if ws is not None:
            await ws.close()
        if reader_task is not None:
            with contextlib.suppress(ElgatoConnectionError):
                await reader_task

    async def close(self) -> None:
        """Close open client session.

        A session the client created itself is dropped too, so a later
        `connect()` creates a fresh one instead of reusing the closed one.
        """
        await self.disconnect()
        if self.session and self._close_session:
            await self.session.close()
            self.session = None
            self._close_session = False

    async def __aenter__(self) -> Self:
        """Async enter."""
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        """Async exit."""
        await self.close()
