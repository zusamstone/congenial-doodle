from collections.abc import AsyncGenerator

import pytest
from fastapi.testclient import TestClient

from engine.runtime import EngineError
from engine.server import Engine
from tests.test_api import FakeEngine, client, engine  # noqa: F401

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
    assert "settings" in refused.json()["error"]["message"]

    assert client.patch("/api/system/settings", json={"other_apps": True}).status_code == 200
    assert [m["id"] for m in client.get("/v1/models").json()["data"]] == ["acme/model.gguf"]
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


@pytest.mark.asyncio
async def test_engine_needs_a_model() -> None:
    with pytest.raises(EngineError, match="No model"):
        await Engine().forward(b"{}")
