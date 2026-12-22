import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reefvision.api.browser_origin import BrowserWriteOriginMiddleware
from reefvision.config import Settings
from reefvision.desktop import parse_args


@pytest.mark.parametrize("address", ["0.0.0.0", "::", "192.0.2.1"])
def test_desktop_command_requires_a_loopback_listener(address: str) -> None:
    with pytest.raises(SystemExit):
        parse_args(["--host", address])


def test_desktop_accepts_the_default_bound_address() -> None:
    assert parse_args(["--host", "127.0.0.1"]).host == "127.0.0.1"


def test_origin_policy_matches_the_configured_research_client() -> None:
    settings = Settings(web_origin="https://field-station.example")
    assert settings.permits_browser_origin("https://field-station.example")
    assert settings.permits_browser_origin("http://tauri.localhost")
    assert settings.permits_browser_origin("http://127.0.0.1:5174")
    assert not settings.permits_browser_origin("https://unrelated.example")
    assert not settings.permits_browser_origin("null")


def test_packaged_webview_limits_executable_content() -> None:
    path = Path(__file__).resolve().parents[4] / "apps/web/src-tauri/tauri.conf.json"
    policy = json.loads(path.read_text(encoding="utf8"))["app"]["security"]["csp"]
    assert isinstance(policy, dict)
    assert policy["script-src"] == ["'self'"]
    assert policy["object-src"] == ["'none'"]
    assert policy["base-uri"] == ["'none'"]
    assert "http://127.0.0.1:*" in policy["connect-src"]


def test_browser_policy_keeps_foreign_writes_out_of_the_handler() -> None:
    app = FastAPI()
    app.add_middleware(BrowserWriteOriginMiddleware, settings=Settings())
    calls = []

    @app.post("/sample")
    def sample() -> bool:
        calls.append(True)
        return True

    client = TestClient(app)
    assert (
        client.post("/sample", headers={"Origin": "https://unrelated.example"}).status_code == 403
    )
    assert calls == []
    assert client.post("/sample", headers={"Origin": "https://tauri.localhost"}).status_code == 200
    assert client.post("/sample").status_code == 200
    assert len(calls) == 2


def test_packaged_sidecar_serves_only_loopback_host_names() -> None:
    from reefvision.api.browser_origin import DesktopHostMiddleware

    app = FastAPI()
    app.add_middleware(DesktopHostMiddleware)

    @app.get("/sample")
    def sample() -> bool:
        return True

    client = TestClient(app)
    for local in ("127.0.0.1:12345", "localhost:8080", "[::1]:5050"):
        assert client.get("/sample", headers={"host": local}).status_code == 200
    for other in ("field.example", "external.example@localhost", "localhost:bad"):
        assert client.get("/sample", headers={"host": other}).status_code == 400
