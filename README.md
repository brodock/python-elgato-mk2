# Elgato Key Light Air MK.2

This asynchronous Python client controls and monitors the Elgato Key Light Air MK.2. Unlike earlier models, the MK.2 uses JSON-RPC 2.0 over
a WebSocket on port `9123` and accepts only mutual TLS (mTLS) connections.

**You must extract a valid Elgato client certificate and its matching private key yourself.** Without these
[credentials](#client-certificate-and-private-key), the client cannot connect to the light.

For the other Elgato lights (Key Light, Key Light Air, Key Light Mini, Light Strip), use [`elgato`][elgato] instead.

## Installation

Use Python 3.14.2 or later in a virtual environment.

```bash
python -m pip install "elgato-mk2==1.0.0a2"
```

## Client certificate and private key

The light accepts only a valid client certificate signed by Elgato's certificate authority (CA). A self-signed certificate or a mismatched
private key will not work. This package neither includes nor extracts these credentials.

Provide both files in PEM format. The examples look for them in the current working directory:

- `client.crt.pem` — the client certificate, passed as `client_cert`
- `client.key.pem` — the matching private key, passed as `client_key`

Each Python example below is a separate script. Replace `192.168.1.123` with the light's IP address and adjust the file paths if needed.

The client presents your certificate but does **not** verify the light's certificate. Use it only on a trusted network.

## Read device information and state

Start here to check connectivity without changing the light. The optional port, request timeout and heartbeat below show their default
values.

```python
import asyncio

from elgato_mk2 import ElgatoMk2


async def main() -> None:
    async with ElgatoMk2(
        "192.168.1.123",
        client_cert="client.crt.pem",
        client_key="client.key.pem",
        port=9123,
        request_timeout=8,
        heartbeat=10,
    ) as elgato:
        print(await elgato.info())
        print(await elgato.state())


if __name__ == "__main__":
    asyncio.run(main())
```

The first request opens the connection. Later requests reuse it. The timeout covers the entire request, including connection setup. The
heartbeat helps detect a lost connection. After a disconnect, the next request reconnects. The client does not retry failed requests.

Leaving the context closes the connection. If you supply an `aiohttp.ClientSession` using the `session` argument, you must close that
session yourself.

## Light control

This turns the light on at 80% brightness and 200 mired, then dims it to 40%. Each call changes only the fields you pass. Brightness must be
0–100 and color temperature 143–344 mired. Invalid values raise `ElgatoError` before the client sends a command.

```python
import asyncio

from elgato_mk2 import ElgatoMk2


async def main() -> None:
    async with ElgatoMk2(
        "192.168.1.123",
        client_cert="client.crt.pem",
        client_key="client.key.pem",
    ) as elgato:
        await elgato.light(on=True, brightness=80, temperature=200)
        await elgato.light(brightness=40)


if __name__ == "__main__":
    asyncio.run(main())
```

## Power-on behavior

Save the brightness and color temperature the light should use when power is restored, then read the settings back.

```python
import asyncio

from elgato_mk2 import ElgatoMk2, PowerOnBehavior


async def main() -> None:
    async with ElgatoMk2(
        "192.168.1.123",
        client_cert="client.crt.pem",
        client_key="client.key.pem",
    ) as elgato:
        await elgato.power_on_behavior(
            behavior=PowerOnBehavior.USE_DEFAULTS,
            brightness=50,
            temperature=230,
        )
        print(await elgato.settings())


if __name__ == "__main__":
    asyncio.run(main())
```

## Device management

Run this script to blink the light. To reboot it instead, replace `await elgato.identify()` with `await elgato.restart()`. Rebooting
interrupts the connection.

```python
import asyncio

from elgato_mk2 import ElgatoMk2


async def main() -> None:
    async with ElgatoMk2(
        "192.168.1.123",
        client_cert="client.crt.pem",
        client_key="client.key.pem",
    ) as elgato:
        await elgato.identify()


if __name__ == "__main__":
    asyncio.run(main())
```

## Push updates

The light sends device information shortly after connecting and pushes state and settings changes from other clients. Pass a synchronous
callback to `listen()`. This script prints updates until you press Ctrl+C. It reconnects after a dropped connection and stops on certificate
errors.

```python
import asyncio

from elgato_mk2 import (
    ElgatoAuthenticationError,
    ElgatoConnectionError,
    ElgatoMk2,
    Info,
    Settings,
    State,
)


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
            except ElgatoAuthenticationError:
                raise
            except ElgatoConnectionError:
                await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
```

Calls such as `state()` and `light()` can run concurrently with `listen()` on the same connection. The light does not echo your own changes,
so refresh your state after calling `light()` or `power_on_behavior()`. Cancelling `listen()` stops callbacks and leaves the connection
open.

## Error handling

Catch `ElgatoAuthenticationError` before its parent `ElgatoConnectionError`. Both inherit from `ElgatoError`. Missing or unreadable PEM
files can raise an ordinary `OSError`.

```python
import asyncio

from elgato_mk2 import (
    ElgatoAuthenticationError,
    ElgatoConnectionError,
    ElgatoError,
    ElgatoMk2,
)


async def main() -> None:
    async with ElgatoMk2(
        "192.168.1.123",
        client_cert="client.crt.pem",
        client_key="client.key.pem",
    ) as elgato:
        try:
            await elgato.light(on=True)
        except ElgatoAuthenticationError as error:
            print("Check the client certificate and key:", error)
        except ElgatoConnectionError as error:
            print("Could not reach the light:", error)
        except ElgatoError as error:
            print("Invalid value or device error:", error)
        except OSError as error:
            print("Check the PEM files:", error)


if __name__ == "__main__":
    asyncio.run(main())
```

## Development

From a checkout of this repository, install [uv](https://docs.astral.sh/uv/) and [Task](https://taskfile.dev/). Run the following commands
from the repository root. Tests use a simulated WebSocket and need no physical light or client certificate.

```bash
task check
```

This installs locked dependencies, checks lint, formatting and types, runs pytest with a 95% coverage threshold, and runs `task inspect`.

Run `task inspect` on its own to build and list the current wheel and source archive. CI fails before upload if either archive contains
unexpected files or omits required files. The wheel contains the library, typing marker, license and package metadata. The source archive
also includes tests, JSON fixtures, Python examples, the README, build configuration and Hatchling’s automatic `.gitignore` entry. CI
verifies that the source archive contains an exact copy of `uv.lock` and that the wheel excludes it. Run `uv sync --locked` from the
unpacked source archive to reproduce the project's development dependencies.

To reproduce the CI matrix locally, use a separate environment for each interpreter. Otherwise `uv` can reuse Python 3.14.2 for the 3.14
check.

```bash
matrix_dir=$(mktemp -d)
UV_PROJECT_ENVIRONMENT="$matrix_dir/min" UV_PYTHON=3.14.2 task sync test
UV_PROJECT_ENVIRONMENT="$matrix_dir/current" UV_PYTHON=3.14 task check
UV_PROJECT_ENVIRONMENT="$matrix_dir/next" UV_PYTHON=3.15 task sync test
```

## GitHub and PyPI releases

Run `uv version 1.0.0a3` (substitute the next version) and commit both `pyproject.toml` and `uv.lock` in a pull request. Update the
installation example when the new version is available on PyPI.

When the version increases on `main` and all CI checks pass, Actions tags the tested commit (for example, `v1.0.0a3`) and creates a GitHub
release with generated notes, the wheel and the source archive. Alpha, beta and release candidate versions are marked as prereleases. After
the GitHub release succeeds, a separate job uploads those same files to PyPI, including prereleases.

[PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/) authorizes the GitHub repository `brodock/python-elgato-mk2`, workflow
`ci.yml` and environment `pypi`. The environment allows deployments from `main` only. No PyPI token is required. If only the PyPI upload
fails, rerun the failed job in the original workflow run to reuse the release artifacts.

For the first release of an existing version, open **Actions → CI → Run workflow**, select `main` and check **Release the current version on
GitHub and PyPI**. For a failed release, rerun the original job. It can reuse a tag on the same commit and will never move a tag. If an
upload left a draft, inspect it before retrying.

## Authors & contributors

This package is created by [Gabriel Mazzetto][brodock] as a rewrite of [`python-elgato`][python-elgato] by [Franck Nijhof][frenck], for the
Key Light Air MK.2.

## License

[MIT](LICENSE)

[brodock]: https://github.com/brodock
[elgato]: https://pypi.org/project/elgato/
[frenck]: https://github.com/frenck
[python-elgato]: https://github.com/frenck/python-elgato
