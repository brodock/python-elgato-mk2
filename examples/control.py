# pylint: disable=W0621
"""Asynchronous Python client for the Elgato Key Light Air MK.2."""

import asyncio

from elgato_mk2 import ElgatoMk2, State


async def main() -> None:
    """Show example on controlling your Elgato Key Light Air MK.2 device."""
    async with ElgatoMk2(
        host="192.168.1.123",
        client_cert="client.crt.pem",
        client_key="client.key.pem",
    ) as elgato:
        print(await elgato.info())
        print(await elgato.settings())

        state: State = await elgato.state()
        print(state)

        await elgato.light(on=(not state.on))


if __name__ == "__main__":
    asyncio.run(main())
