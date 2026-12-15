"""Run the README scripts against the simulated device."""

import json
import runpy
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from elgato_mk2 import ElgatoAuthenticationError, ElgatoMk2

from .conftest import FakeWebSocket, FakeWSConnect, load_fixture

README = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
SCRIPTS = {
    section.splitlines()[0]: section.split("```python\n")[1].split("```")[0] for section in README.split("\n## ") if "```python" in section
}
REQUESTS = {
    "Read device information and state": ["get.elgato.accessory-info", "get.elgato.lights"],
    "Light control": ["put.elgato.lights", "put.elgato.lights"],
    "Power-on behavior": ["get.elgato.lights.settings", "put.elgato.lights.settings", "get.elgato.lights.settings"],
    "Device management": ["post.elgato.identify"],
    "Push updates": [],
    "Error handling": ["put.elgato.lights"],
}


@pytest.mark.parametrize("heading", REQUESTS)
def test_readme_script(
    heading: str,
    tmp_path: Path,
    responses: FakeWebSocket,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Run each script as __main__, including the listener until a failed reconnect."""
    assert len(SCRIPTS) == README.count("```python") == len(REQUESTS)
    script = tmp_path / "example.py"
    script.write_text(SCRIPTS[heading], encoding="utf-8")
    responses.results = {
        "get.elgato.accessory-info": json.loads(load_fixture("accessory-info.json")),
        "get.elgato.lights": json.loads(load_fixture("lights.json")),
        "get.elgato.lights.settings": json.loads(load_fixture("lights-settings.json")),
        "put.elgato.lights": {},
        "put.elgato.lights.settings": {},
        "post.elgato.identify": {},
    }
    monkeypatch.setattr(ElgatoMk2, "_get_ssl_context", AsyncMock(return_value=None))
    connect = MagicMock(side_effect=[FakeWSConnect(responses), ElgatoAuthenticationError])
    monkeypatch.setattr(aiohttp.ClientSession, "ws_connect", connect)

    if heading == "Push updates":
        responses.push({"method": "notification.elgato.lights", "params": responses.results["get.elgato.lights"]})
        responses.push_message(None)  # Disconnect after delivering one update.

        async def wait_for_reconnect(delay: float) -> None:
            if delay == 5:
                assert not responses.closed
                responses.closed = True

        sleep = AsyncMock(side_effect=wait_for_reconnect)
        monkeypatch.setattr("asyncio.sleep", sleep)
        with pytest.raises(ElgatoAuthenticationError):
            runpy.run_path(str(script), run_name="__main__")
        sleep.assert_any_await(5)
        assert "State(" in capsys.readouterr().out
    else:
        runpy.run_path(str(script), run_name="__main__")
    assert [request["method"] for request in responses.sent] == REQUESTS[heading]
