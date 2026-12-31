from collections.abc import AsyncGenerator

import pytest
from fastapi.testclient import TestClient

from engine.runtime import EngineError
from engine.server import Engine
from tests.test_api import FakeEngine, client, engine  # noqa: F401
from tests.test_gguf import LLAMA, header
from utils.portable_paths import get_models_dir

ASK = {"messages": [{"role": "user", "content": "Hi"}]}


async def _forward(body: bytes) -> tuple[int, str, AsyncGenerator[bytes, None]]:
    async def content() -> AsyncGenerator[bytes, None]:
        yield b"data: " + body

    return 200, "text/event-stream", content()


def test_is_off_until_turned_on(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(engine, "forward", _forward, raising=False)
    assert client.get("/v1/models").status_code == 403
    refused = client.post("/v1/chat/completions", json=ASK)
    assert refused.status_code == 403
    assert "Local server" in refused.json()["error"]["message"]

    assert client.patch("/api/system/settings", json={"other_apps": True}).status_code == 200
    assert client.get("/v1/models").json()["object"] == "list"
    answer = client.post("/v1/chat/completions", json=ASK)
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("text/event-stream")
    assert b"Hi" in answer.content

    website = client.post("/v1/chat/completions", json=ASK, headers={"Origin": "https://x.com"})
    assert website.status_code == 403
    other_pc = client.get("/v1/models", headers={"Host": "192.168.1.5:8000"})
    assert other_pc.status_code == 403


def test_says_when_no_model_is_loaded(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(engine, "forward", Engine().forward, raising=False)
    client.patch("/api/system/settings", json={"other_apps": True})
    answer = client.post("/v1/chat/completions", json=ASK)
    assert answer.status_code == 503
    assert "No model is loaded" in answer.json()["error"]["message"]


def test_loads_the_model_that_is_named(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(engine, "forward", _forward, raising=False)
    monkeypatch.setattr("api.routes.models.memory_available", lambda: 60 * 2**30)
    file = get_models_dir() / "acme" / "named" / "Named-1B-Q4_K_M.gguf"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(header(arch="llama", **LLAMA))
    client.patch("/api/system/settings", json={"other_apps": True})
    assert "acme/named/Named-1B-Q4_K_M.gguf" in [
        model["id"] for model in client.get("/v1/models").json()["data"]
    ]
    client.post("/v1/chat/completions", json={**ASK, "model": "gpt-4"})
    assert engine.model == "acme/model.gguf", "An unknown name gets the loaded model"
    assert client.post(
        "/v1/chat/completions", json={**ASK, "model": "named-1b-q4_k_m"}
    ).is_success
    assert engine.model == "acme/named/Named-1B-Q4_K_M.gguf"
    file.unlink()


@pytest.mark.asyncio
async def test_engine_needs_a_model() -> None:
    with pytest.raises(EngineError, match="No model"):
        await Engine().forward(b"{}")
