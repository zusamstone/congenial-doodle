import json
import threading
import time
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from fastapi.testclient import TestClient

import card
from engine.runtime import EngineError
from engine.server import Engine
from other_app_requests import BadRequest, for_engine, read
from services import services
from tests.test_api import FakeEngine, client, engine, new_chat, reply  # noqa: F401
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


def test_a_chat_keeps_its_model(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(engine, "forward", _forward, raising=False)
    monkeypatch.setattr("api.routes.models.memory_available", lambda: 60 * 2**30)
    monkeypatch.setattr(card, "QUIET_SECONDS", 1)
    mine, theirs = "acme/mine/Mine-1B.gguf", "acme/named/Named-1B.gguf"
    files = [get_models_dir() / name for name in (mine, theirs)]
    for file in files:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(header(arch="llama", **LLAMA))
    client.patch("/api/system/settings", json={"other_apps": True})
    chat = new_chat(client)
    reply(client, chat, content="Hi", model=mine)
    assert engine.model == mine

    answers: list[Any] = []
    ask = threading.Thread(target=lambda: answers.append(
        client.post(
            "/v1/chat/completions", json={**ASK, "model": theirs}, headers={"X-Title": "Editor"}
        )
    ))
    ask.start()
    deadline = time.monotonic() + 3
    while not (state := client.get("/api/system/engine").json())["waiting"]:
        assert time.monotonic() < deadline
    assert state["waiting"] == [{"kind": "app", "label": "Editor", "model": theirs}]
    assert state["card"] is None and engine.model == mine
    ask.join(5)
    assert answers[0].is_success and engine.model == theirs

    reply(client, chat, content="And now?", model=mine)
    assert engine.model == mine
    assert client.get(f"/api/chat/{chat}/messages").json()[-1]["extra"]["model"] == mine
    client.patch(f"/api/chat/{chat}", json={"model": theirs})
    assert client.get("/api/chat/").json()[0]["model"] == theirs
    for file in files:
        file.unlink()
    assert services.card.holder is None


def test_passes_on_only_known_fields() -> None:
    asked = read(json.dumps({
        **ASK, "model": "x", "n_discard": -5, "grammar": "root ::= x", "max_tokens": 10**9,
        "temperature": 0, "chat_template_kwargs": {"enable_thinking": False, "x": {"a": 1}},
    }).encode())
    assert asked["model"] == "x"
    assert json.loads(for_engine(asked, 4096)) == {
        **ASK, "max_tokens": 4096, "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    assert "max_tokens" not in json.loads(for_engine({**asked, "max_tokens": -1}, 4096))


@pytest.mark.parametrize("address", [
    "https://example.com/a.png", "file:///etc/passwd", "http://127.0.0.1/a", None,
])
def test_refuses_addresses_of_pictures(address: str | None) -> None:
    part = {"type": "image_url", "image_url": {"url": address}}
    with pytest.raises(BadRequest, match="pictures as data"):
        read(json.dumps({"messages": [{"role": "user", "content": [part]}]}).encode())


@pytest.mark.parametrize("body", [
    b"no", b"[]", b"{}", b'{"messages": ["x"]}',
    b'{"messages": [{"role": "user", "content": [{"type": "video_url"}]}]}',
])
def test_refuses_what_it_does_not_understand(body: bytes) -> None:
    with pytest.raises(BadRequest):
        read(body)


def test_says_what_was_wrong(
    client: TestClient, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    client.patch("/api/system/settings", json={"other_apps": True})
    assert client.post("/v1/chat/completions", content=b"[]").status_code == 400
    monkeypatch.setattr("api.routes.other_apps.MAX_BYTES", 10)
    large = client.post("/v1/chat/completions", json=ASK)
    assert large.status_code == 413 and "too large" in large.json()["error"]["message"]
