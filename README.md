# Python: Asynchronous client for the Elgato Key Light Air MK.2

Asynchronous Python client for the Elgato Key Light Air MK.2.

## About

The Key Light Air MK.2 no longer has the REST API that other Elgato lights
use. It speaks JSON-RPC 2.0 over a WebSocket on port `9123`, and accepts only
mutual TLS (mTLS) connections. This package talks that protocol, so other
programs (such as Home Assistant) can control and monitor the light.

For the other Elgato lights (Key Light, Key Light Air, Key Light Mini, Light
Strip), use [`elgato`][elgato] instead.

## Installation

Requires Python 3.14.2 or later, matching the minimum for Home Assistant Core 2026.12.2.

```bash
python -m pip install "elgato-mk2==1.0.0a2"
```

## Client certificate

The light only accepts connections from a client certificate signed by
Elgato's CA. You have to provide that certificate and its private key as PEM
files. This package does not include one.

## Usage

The client is an async context manager, and every API call is a coroutine:

```python
import asyncio

from elgato_mk2 import ElgatoMk2, State


async def main() -> None:
    async with ElgatoMk2(
        "192.168.1.123",
        client_cert="client.crt.pem",
        client_key="client.key.pem",
    ) as elgato:
        print(await elgato.info())

        state: State = await elgato.state()
        print(state)

        # Toggle the light
        await elgato.light(on=(not state.on))


if __name__ == "__main__":
    asyncio.run(main())
```

### Light control

`light()` changes only the fields you pass. The light keeps the others:

```python
# Turn on with brightness (0-100) and color temperature (in mired, 143-344)
await elgato.light(on=True, brightness=80, temperature=200)

# Change only the brightness
await elgato.light(brightness=40)
```

Values out of range raise `ElgatoError` before anything is sent.

### Power-on behavior

Set what the light does when it gets power:

```python
from elgato_mk2 import PowerOnBehavior

await elgato.power_on_behavior(
    behavior=PowerOnBehavior.USE_DEFAULTS,
    brightness=50,
    temperature=230,
)

settings = await elgato.settings()
```

### Device management

```python
# Make the light blink to identify it
await elgato.identify()

# Reboot the light
await elgato.restart()
```

### Push updates

The light pushes a notification when another client changes its state or
settings, and sends its device info shortly after connecting. `listen()` hands
each one to a callback, as a `State`, `Settings` or `Info`. It runs until the
connection closes, then raises `ElgatoConnectionError`:

```python
import asyncio

from elgato_mk2 import ElgatoConnectionError, ElgatoMk2, Info, Settings, State


def on_update(update: State | Settings | Info) -> None:
    print(update)


async def main() -> None:
    async with ElgatoMk2(
        "192.168.1.123",
        client_cert="client.crt.pem",
        client_key="client.key.pem",
    ) as elgato:
        while True:
            try:
                await elgato.connect()
                await elgato.listen(on_update)
            except ElgatoConnectionError:
                await asyncio.sleep(5)  # wait, then reconnect
```

Calls such as `state()` and `light()` can run at the same time as `listen()`.
They share its connection.

The light doesn't push changes made through the same client back to it, so
update your own state after calling `light()` or `power_on_behavior()`.
Cancelling `listen()` stops the callbacks and leaves the connection open.

### Connection

The client opens one connection on first use and reuses it for every call. If
the connection drops, the next call reconnects. A WebSocket heartbeat detects
a light that lost power or Wi-Fi.

```python
ElgatoMk2(
    "192.168.1.123",
    client_cert="client.crt.pem",
    client_key="client.key.pem",
    port=9123,  # the light's WebSocket port
    request_timeout=8,  # seconds to wait for a reply
    heartbeat=10,  # seconds between pings; no pong within half closes the connection
)
```

You can pass your own `aiohttp.ClientSession` with `session=...`. The client
leaves a session you pass in open when it closes.

The client does not check the light's certificate, and does not retry failed
calls.

### Error handling

All exceptions inherit from `ElgatoError`:

```python
from elgato_mk2 import ElgatoAuthenticationError, ElgatoConnectionError, ElgatoError

try:
    await elgato.light(on=True)
except ElgatoAuthenticationError:
    # The light rejected the client certificate, or it could not be loaded
    ...
except ElgatoConnectionError:
    # Timeout, or the connection could not be opened or was lost
    ...
except ElgatoError:
    # Invalid value, or the light returned an error
    ...
```

## Development

Install [uv](https://docs.astral.sh/uv/) and [Task](https://taskfile.dev/).
The tests use a simulated WebSocket and need no physical light or client certificate.

```bash
task check
```

This installs locked dependencies, checks lint, formatting and types, runs
pytest with a 95% coverage threshold, and runs `task inspect`.

Run `task inspect` on its own to build and list the current wheel and source
archive. CI fails before upload if either archive contains unexpected files
or omits required files. The wheel contains the library, typing marker, license
and package metadata. The source archive also includes tests, JSON fixtures,
Python examples, the README, build configuration and Hatchling’s automatic
`.gitignore` entry. CI verifies that the source archive contains an exact copy
of `uv.lock` and that the wheel excludes it. Run `uv sync --locked` from the
unpacked source archive to reproduce the project's development dependencies.

To reproduce the CI matrix locally, run:

```bash
UV_PYTHON=3.14.2 task sync test
UV_PYTHON=3.14 task check
UV_PYTHON=3.15 task sync test
```

## GitHub and PyPI releases

Run `uv version 1.0.0a3` (substitute the next version) and commit both
`pyproject.toml` and `uv.lock` in a pull request. Update the installation example
when the new version is available on PyPI.

When the version increases on `main` and all CI checks pass, Actions tags
the tested commit (for example, `v1.0.0a3`) and creates a GitHub release with
generated notes, the wheel and the source archive. Alpha, beta and release
candidate versions are marked as prereleases. After the GitHub release succeeds,
a separate job uploads those same files to PyPI, including prereleases.

[PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/) authorizes
the GitHub repository `brodock/python-elgato-mk2`, workflow `ci.yml` and
environment `pypi`. The environment allows deployments from `main` only.
No PyPI token is required. If only the PyPI upload fails, rerun the failed
job in the original workflow run to reuse the release artifacts.

For the first release of an existing version, open **Actions → CI → Run workflow**,
select `main` and check **Release the current version on GitHub and PyPI**.
For a failed release, rerun the original job. It can reuse a tag on the same
commit and will never move a tag. If an upload left a draft, inspect it before
retrying.

## Authors & contributors

This package is a rewrite of [`python-elgato`][python-elgato] by
[Franck Nijhof][frenck], for the Key Light Air MK.2.

## License

[MIT](LICENSE)

[elgato]: https://pypi.org/project/elgato/
[frenck]: https://github.com/frenck
[python-elgato]: https://github.com/frenck/python-elgato
