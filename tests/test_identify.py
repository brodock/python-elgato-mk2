"""Tests for the identify method of ElgatoMk2."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from elgato_mk2 import ElgatoMk2

    from .conftest import FakeWebSocket


async def test_identify(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test identifying the Elgato MK.2 device."""
    responses.results["post.elgato.identify"] = {}

    await elgato.identify()

    assert responses.sent[-1]["method"] == "post.elgato.identify"
