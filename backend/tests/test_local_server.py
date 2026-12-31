import asyncio
import json
import socket
import time
from collections.abc import AsyncGenerator, Iterator
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

import server_log as log_module
from main import app, for_other_apps
from server_log import app_name, server_log
from services import get_services
from tests.test_api import FakeEngine, client, engine  # noqa: F401

QUESTION = "What is my secret?"
ASK = {"model": "gpt-4", "messages": [{"role": "user", "content": QUESTION}]}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def _forward(_body: bytes) -> tuple[int, str, AsyncGenerator[bytes, None]]:
    async def content() -> AsyncGenerator[bytes, None]:
        for part in (
            {"choices": [{"delta": {"content": "It is "}}]},
            {"choices": [{"delta": {"content": "blue."}}]},
            {"choices": [], "usage": {"completion_tokens": 7}},
        ):
            line = f"data: {json.dumps(part)}\n\n".encode()
            # Pieces don't end where lines do.
            yield line[:9]
            yield line[9:]
        yield b"data: [DONE]\n\n"

    return 200, "text/event-stream", content()


@pytest.fixture
def running(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> Iterator[tuple[TestClient, int]]:
    """The app with its local server on, and the port of that."""
    monkeypatch.setattr(engine, "forward", _forward, raising=False)
    for_other_apps.dependency_overrides[get_services] = app.dependency_overrides[get_services]
    port = free_port()
    change(client, other_apps=True, server_port=port, server_log="off")
    client.delete("/api/server/log")
    yield client, port
    change(client, other_apps=False, server_port=8001, server_log="off")
    client.delete("/api/server/log")
    for_other_apps.dependency_overrides.clear()


def change(client: TestClient, **changes: object) -> None:  # noqa: F811
    response = client.patch("/api/system/settings", json=changes)
    assert response.is_success, response.text


def ask(port: int, **headers: str) -> httpx.Response:
    return httpx.post(
        f"http://127.0.0.1:{port}/v1/chat/completions", json=ASK, headers=headers, trust_env=False
    )


def test_starts_moves_and_stops(running: tuple[TestClient, int]) -> None:
    client, port = running  # noqa: F811
    assert client.get("/api/server/").json()["running"]
    assert "blue" in ask(port).text
    # Nothing but the models is on this port.
    assert httpx.get(f"http://127.0.0.1:{port}/api/chat/", trust_env=False).status_code == 404
    assert ask(port, Origin="https://x.com").status_code == 403
    assert ask(port, Host="192.168.1.5").status_code == 403

    other = free_port()
    change(client, server_port=other)
    assert ask(other).is_success
    with pytest.raises(httpx.ConnectError):
        ask(port)

    change(client, other_apps=False)
    assert not client.get("/api/server/").json()["running"]
    with pytest.raises(httpx.ConnectError):
        ask(other)


def test_keeps_the_old_port_when_the_new_one_is_taken(running: tuple[TestClient, int]) -> None:
    client, port = running  # noqa: F811
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        refused = client.patch(
            "/api/system/settings", json={"server_port": other.getsockname()[1]}
        )
    assert refused.status_code == 409 and "another program" in refused.json()["detail"]
    assert client.get("/api/system/settings").json()["server_port"] == port
    assert ask(port).is_success


def test_records_only_what_was_chosen(running: tuple[TestClient, int]) -> None:
    client, port = running  # noqa: F811
    ask(port)
    assert client.get("/api/server/log").json() == [] and not server_log.path.exists()

    change(client, server_log="requests")
    ask(port, **{"X-Title": "My editor"})
    [entry] = client.get("/api/server/log").json()
    assert (entry["app"], entry["model"], entry["status"]) == ("My editor", "gpt-4", 200)
    assert entry["tokens"] == 7 and not entry["stopped"]
    assert "secret" not in server_log.path.read_text() and "blue" not in str(entry)

    change(client, server_log="text")
    ask(port)
    ask(port, Origin="app://obsidian.md")
    refused, newest, _ = client.get("/api/server/log").json()
    assert (newest["question"], newest["answer"]) == (QUESTION, "It is blue.")
    assert refused["status"] == 403 and "Only this PC" in refused["error"]

    assert client.delete("/api/server/log").status_code == 204
    assert client.get("/api/server/log").json() == [] and not server_log.path.exists()


def test_the_log_stays_small(
    running: tuple[TestClient, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = running  # noqa: F811
    monkeypatch.setattr(log_module, "MAX_LOG", 2000)
    for number in range(60):
        server_log._write({"number": number})
    server_log._write({"number": 60, "text": "x" * 1500})
    server_log._write({"number": 61, "text": "x" * 100})
    assert server_log.size() <= 2000
    assert client.get("/api/server/log").json()[0]["number"] == 61


@pytest.mark.asyncio
async def test_clearing_forgets_what_still_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_log, "record", "text")
    asked = server_log.begin("App", "/v1/chat/completions")
    asked.read_question(json.dumps(ASK).encode())
    assert asked.question == QUESTION and server_log.current
    await server_log.clear()
    await asyncio.shield(server_log.end(asked, 200, False))
    assert "secret" not in server_log.path.read_text()
    assert not server_log.current
    await server_log.clear()


@pytest.mark.parametrize(("agent", "name"), [
    ("OpenAI/Python 2.1.0", "A Python program"), ("python-httpx/0.28", "A Python program"),
    ("curl/8.5.0", "curl"), ("Zed/0.200 (windows)", "Zed"), ("", "An app"),
])
def test_names_the_app(agent: str, name: str) -> None:
    assert app_name(Headers({"user-agent": agent})) == name


def test_shows_who_waits_for_the_model(running: tuple[TestClient, int]) -> None:
    client, port = running  # noqa: F811
    card = app.dependency_overrides[get_services]().card
    held = client.portal.call(card.take, "chat", "A chat")
    with ThreadPoolExecutor() as pool:
        answer = pool.submit(ask, port, **{"X-Title": "My editor"})
        for _ in range(100):
            current = client.get("/api/server/").json()["current"]
            if current and current[0]["waiting"]:
                break
            time.sleep(0.02)
        assert current[0]["app"] == "My editor" and current[0]["waiting"]
        [waiting] = client.get("/api/system/engine").json()["waiting"]
        assert waiting["label"] == "My editor"
        client.portal.call(held.release)
        assert answer.result().is_success
    assert client.get("/api/server/").json()["current"] == []
