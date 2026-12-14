"""Tests for the restart method of ElgatoMk2."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from elgato_mk2 import ElgatoMk2

    from .conftest import FakeWebSocket


async def test_restart(elgato: ElgatoMk2, responses: FakeWebSocket) -> None:
    """Test restarting the Elgato MK.2 device."""
    responses.results["post.elgato.restart"] = {}

    await elgato.restart()

    assert responses.sent[-1]["method"] == "post.elgato.restart"
