import asyncio
import base64
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any, AsyncGenerator, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from api.routes.models import memory_warning
from engine.runtime import EngineError
from engine.server import ContextFullError
from hub import fit
from main import app
from services import Services, get_services
from tests.test_gguf import LLAMA, header
from utils.hardware_detection import HardwareInfo
from utils.portable_paths import get_models_dir


class FakeEngine:
    """Answers like llama.cpp, without a model."""

    def __init__(self) -> None:
        self.model = "acme/model.gguf"
        self.status = "ready"
        self.requests: list[list[dict[str, str]]] = []
        self.max_messages = 100
        self.fail = False
        self.unusable = self.unusable_after_check = False

    context: int | None = None
    memory: dict[str, int] | None = None
    sees_pictures = False
    last_model: str | None = None
    memory: dict[str, int] | None = None

    def is_replying(self) -> bool:
        return False

    async def count_tokens(self, _messages: Any) -> int:
        return 0

    def state(self) -> dict[str, Any]:
        names = ("installed", "problem", "error", "memory", "gpu_layers", "context")
        nothing = dict.fromkeys(names)
        return {
            **nothing, "status": self.status, "model": self.model, "guesses": self.guesses
        }

    async def chat(
        self, messages: list[dict[str, str]], _sampling: dict[str, Any]
    ) -> AsyncGenerator[dict[str, Any], None]:
        self.requests.append(messages)
        self.sampling = _sampling
        if len(messages) > self.max_messages:
            raise ContextFullError("too long")
        yield {"thinking": "Hmm"}
        yield {"text": "Hello "}
        if self.fail:
            raise EngineError("It broke")
        yield {"text": "there"}
        yield {"stats": {"tokens": 2, "tokens_per_second": 50.0}}

    async def load(self, model: str, _path: Any, _hardware: Any, *settings: Any) -> None:
        self.model, self.loaded_with = model, settings
        self.status = "ready"

    async def prepare(self, _hardware: Any) -> None:
        self.unusable = self.unusable_after_check

    def gpu_unusable(self) -> bool:
        return self.unusable

    def has_loaded(self, *_: Any) -> bool:
        return False

    guesses = False

    def ram_in_use(self) -> int:
        return 0

    async def unload(self) -> None:
        self.model, self.status = "", "stopped"


@pytest.fixture
def engine() -> FakeEngine:
    return FakeEngine()


@pytest.fixture
def client(engine: FakeEngine) -> Iterator[TestClient]:
    services = Services()
    services.engine = engine  # type: ignore[assignment]
    app.dependency_overrides[get_services] = lambda: services
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        yield test_client
    app.dependency_overrides.clear()


def reply(client: TestClient, chat: int, **body: Any) -> list[dict[str, Any]]:
    response = client.post(f"/api/chat/{chat}/reply", json=body)
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def chosen_in(style: dict[str, Any]) -> dict[str, Any]:
    """What was chosen in a style or a model's settings, without what wasn't."""
    return {name: value for name, value in style.items() if value is not None}


def new_chat(client: TestClient) -> int:
    return client.post("/api/chat/", json={}).json()["id"]


def messages(client: TestClient, chat: int) -> list[tuple[str, str]]:
    found = client.get(f"/api/chat/{chat}/messages").json()
    return [(m["role"], m["content"]) for m in found]


def test_health(client: TestClient) -> None:
    assert client.get("/api/health").json()["app"] == "congenial-doodle"


def test_streams_and_saves_a_reply(client: TestClient) -> None:
    chat = new_chat(client)
    events = reply(client, chat, content="Hi, how are you?")
    assert [e["type"] for e in events] == ["user", "thinking", "text", "text", "done"]
    assert events[-1]["message"]["content"] == "Hello there"
    assert events[-1]["message"]["extra"]["tokens_per_second"] == 50.0
    assert messages(client, chat) == [("user", "Hi, how are you?"), ("assistant", "Hello there")]
    [listed] = [c for c in client.get("/api/chat/").json() if c["id"] == chat]
    assert listed["title"] == "Hi, how are you?" and listed["updated_at"].endswith("Z")


def test_regenerates_and_edits(client: TestClient) -> None:
    chat = new_chat(client)
    first = reply(client, chat, content="One")[0]["message"]["id"]
    reply(client, chat, content="Two")
    reply(client, chat)
    assert [text for _, text in messages(client, chat)] == [
        "One", "Hello there", "Two", "Hello there",
    ]
    reply(client, chat, content="Changed", replace_from=first)
    assert messages(client, chat) == [("user", "Changed"), ("assistant", "Hello there")]


def test_drops_the_oldest_messages_when_a_chat_is_too_long(
    client: TestClient, engine: FakeEngine
) -> None:
    chat = new_chat(client)
    reply(client, chat, content="One")
    engine.max_messages = 1
    assert reply(client, chat, content="Two")[-1]["type"] == "done"
    assert engine.requests[-1] == [{"role": "user", "content": "Two"}]
    last = client.get(f"/api/chat/{chat}/messages").json()[-1]
    assert last["extra"]["left_out"] == 2


def test_keeps_what_was_written_before_a_failure(client: TestClient, engine: FakeEngine) -> None:
    chat = new_chat(client)
    engine.fail = True
    assert reply(client, chat, content="Hi")[-1] == {"type": "error", "error": "It broke"}
    assert messages(client, chat)[-1] == ("assistant", "Hello ")


def test_needs_a_loaded_model(client: TestClient, engine: FakeEngine) -> None:
    chat = new_chat(client)
    engine.status = "idle"
    response = client.post(f"/api/chat/{chat}/reply", json={"content": "Hi"})
    assert response.status_code == 409
    assert messages(client, chat) == []


def test_renames_pins_and_deletes(client: TestClient) -> None:
    chat = new_chat(client)
    reply(client, chat, content="Hi")
    changed = client.patch(f"/api/chat/{chat}", json={"title": "Plans", "pinned": True}).json()
    assert (changed["title"], changed["pinned"]) == ("Plans", True)
    assert client.get("/api/chat/").json()[0]["id"] == chat
    assert client.delete(f"/api/chat/{chat}").status_code == 204
    assert client.get(f"/api/chat/{chat}/messages").status_code == 404


def test_settings(client: TestClient, engine: FakeEngine) -> None:
    assert client.patch("/api/system/settings", json={"system_prompt": "Be brief"}).is_success
    assert client.patch("/api/system/settings", json={"temperature": 9}).status_code == 422
    bad = client.patch("/api/system/settings", json={"models_dir": "relative"})
    assert bad.json()["detail"] == "Enter the full path of the folder."
    assert client.get("/api/system/settings").json()["temperature"] == 0.7
    reply(client, new_chat(client), content="Hi")
    assert engine.requests[-1][0] == {"role": "system", "content": "Be brief"}


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Origin": "null"},
        {"Origin": "http://127.0.0.1:8888"}, {"Origin": "http://localhost:3000"},
        {"Sec-Fetch-Site": "cross-site"},  # How a picture on another page is asked for
        {"Sec-Fetch-Site": "same-site"},  # Another port on localhost
    ],
)
def test_websites_cannot_use_the_api(client: TestClient, headers: dict[str, str]) -> None:
    assert client.get("/api/chat/", headers=headers).status_code == 403


def test_same_origin_local_requests_are_allowed(client: TestClient) -> None:
    headers = {"Origin": "http://127.0.0.1:8000", "Sec-Fetch-Site": "same-origin"}
    assert client.get("/api/chat/", headers=headers).status_code == 200


def test_unknown_api_paths_are_not_pages(client: TestClient) -> None:
    assert client.get("/api/nope").status_code == 404


async def test_keeps_a_reply_that_was_stopped_while_sending(client: TestClient) -> None:
    """Drives the app directly, because the test client can't disconnect midway."""
    chat = new_chat(client)
    body = json.dumps({"content": "Hi"}).encode()
    requests = iter([{"type": "http.request", "body": body, "more_body": False}])
    disconnected = asyncio.Event()

    async def receive() -> dict[str, Any]:
        message = next(requests, None)
        if message is None:
            await disconnected.wait()
            return {"type": "http.disconnect"}
        return message

    async def send(message: dict[str, Any]) -> None:
        if b"Hello" in message.get("body", b""):
            disconnected.set()
            await asyncio.sleep(10)

    path = f"/api/chat/{chat}/reply"
    headers = [(b"host", b"127.0.0.1"), (b"content-type", b"application/json")]
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "headers": headers, "server": ("127.0.0.1", 8000), "client": None,
    }
    await asyncio.wait_for(app(scope, receive, send), 5)
    assert messages(client, chat)[-1] == ("assistant", "Hello ")


def test_warns_before_loading_a_model_that_does_not_fit(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = get_models_dir() / "acme" / "big" / "big-8B-Q4_K_M.gguf"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"GGUF")
    monkeypatch.setattr("library.size_of", lambda *_: 10**15)
    body = {"model": "acme/big/big-8B-Q4_K_M.gguf"}
    refused = client.post("/api/models/load", json=body)
    assert refused.status_code == 409 and "more than this PC" in refused.json()["detail"]
    assert client.post("/api/models/load", json={**body, "force": True}).is_success
    assert engine.model == body["model"]


def test_warns_when_other_apps_use_the_memory() -> None:
    gib = 1024**3
    split = fit.Estimate(fit.PARTIAL, 7 * gib, 9 * gib, 0.4)
    assert memory_warning(split, 10 * gib) is None
    warning = memory_warning(split, 4 * gib)
    assert warning is not None and "9.0 GB of system memory, and only 4.0 GB" in warning


def test_each_model_keeps_its_own_settings(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo
) -> None:
    model = "acme/own/own-8B-Q4_K_M.gguf"
    file = get_models_dir() / model
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(header(arch="llama", **LLAMA))
    monkeypatch.setattr("library.size_of", lambda *_: int(4.9e9))
    monkeypatch.setattr("services.get_hardware_info", lambda: replace(laptop, ram_total=64 * 2**30))
    monkeypatch.setattr("api.routes.models.memory_available", lambda: 60 * 2**30)
    client.get("/api/system/hardware")
    where = {"params": {"model": model}}

    start = client.get("/api/models/settings", **where).json()
    assert start["layers"] == 32 and start["max_context"] == 131072
    assert start["estimate"]["fit"] == fit.GPU and start["warning"] is None

    longer = client.post("/api/models/settings/preview", json={"context": 32768}, **where).json()
    assert longer["estimate"]["fit"] == fit.PARTIAL
    pushed = {"context": 32768, "gpu_layers": 32}
    forced = client.post("/api/models/settings/preview", json=pushed, **where).json()
    assert forced["estimate"]["over_gpu"] and "graphics card" in forced["warning"]
    assert client.get("/api/models/settings", **where).json() == start, "A preview saved something"

    small = client.post(
        "/api/models/settings/preview", json={"small_cache": True}, **where
    ).json()
    assert small["estimate"]["gpu_memory"] < start["estimate"]["gpu_memory"]

    chosen = {"context": 4096, "gpu_layers": 10, "temperature": 0.2, "expert_cache": True}
    saved = client.put("/api/models/settings", json=chosen, **where).json()["chosen"]
    assert {name: value for name, value in saved.items() if value is not None} == chosen
    listed = {m["id"]: m for m in client.get("/api/models/").json()}
    assert listed[model]["gpu_share"] == round(10 / 32, 3)
    assert client.post("/api/models/load", json={"model": model}).is_success
    assert engine.loaded_with == (4096, 10, False, True, True, None, False)
    reply(client, new_chat(client), content="Hi")
    assert engine.sampling["temperature"] == 0.2

    assert client.put("/api/models/settings", json={"context": 1}, **where).status_code == 422
    assert client.delete(f"/api/models/{model}").status_code == 204
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(header(arch="llama", **LLAMA))
    assert client.get("/api/models/settings", **where).json()["chosen"]["context"] is None


def test_estimates_follow_an_engine_that_cannot_use_the_card(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo
) -> None:
    model = "acme/unusable/unusable-8B-Q4_K_M.gguf"
    file = get_models_dir() / model
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(header(arch="llama", **LLAMA))
    monkeypatch.setattr("library.size_of", lambda *_: int(4.9e9))
    monkeypatch.setattr("services.get_hardware_info", lambda: laptop)
    monkeypatch.setattr("api.routes.models.memory_available", lambda: 2**30)

    def fits() -> str:
        return next(m["fit"] for m in client.get("/api/models/").json() if m["id"] == model)

    assert fits() == fit.GPU
    # The first load finds out, and then checks system memory instead.
    engine.unusable_after_check = True
    refused = client.post("/api/models/load", json={"model": model})
    assert refused.status_code == 409 and "system memory" in refused.json()["detail"]
    assert fits() == fit.CPU
    hardware = client.get("/api/system/hardware").json()
    assert hardware["gpus"] and hardware["gpu_unusable"]
    assert hardware["guidance"]["gpu_params"] == 0
    file.unlink()


def test_searches_what_was_written(client: TestClient) -> None:
    chat = new_chat(client)
    reply(client, chat, content="A plan for the garden\nwith 100% more ZUCCHINI and beans")
    found = client.get("/api/chat/search", params={"q": "zucchini"}).json()
    assert [one["chat_id"] for one in found] == [chat]
    assert "100% more ZUCCHINI" in found[0]["snippet"]
    # A percent sign is a wildcard in SQL, and mustn't be one here.
    assert client.get("/api/chat/search", params={"q": "100%z"}).json() == []
    assert client.get("/api/chat/search", params={"q": "z"}).status_code == 422


def test_saves_a_chat_to_a_file(client: TestClient) -> None:
    chat = new_chat(client)
    reply(client, chat, content="What is 1/2: ½?")
    saved = client.get(f"/api/chat/{chat}/export")
    assert saved.headers["content-disposition"].endswith("What%20is%201%202%20%C2%BD.md")
    assert saved.text == (
        "# What is 1/2: ½?\n\n**You**\n\nWhat is 1/2: ½?\n\n**model**\n\nHello there\n"
    )


def test_a_chat_can_have_its_own_instructions(client: TestClient, engine: FakeEngine) -> None:
    chat = new_chat(client)
    client.patch(f"/api/chat/{chat}", json={"system_prompt": "Speak like a pirate"})
    reply(client, chat, content="Hi")
    assert engine.requests[-1][0] == {"role": "system", "content": "Speak like a pirate"}


def test_a_chat_can_have_its_own_style(client: TestClient, engine: FakeEngine) -> None:
    chat = new_chat(client)
    style = {"temperature": 0.1, "thinking": "off", "max_tokens": None}
    client.put(f"/api/chat/{chat}/style", json=style)
    reply(client, chat, content="Hi")
    assert engine.sampling["temperature"] == 0.1 and engine.sampling["reasoning_effort"] == "none"
    assert "max_tokens" not in engine.sampling
    copy = client.post(f"/api/chat/{chat}/copy", json={}).json()["id"]
    assert chosen_in(client.get(f"/api/chat/{copy}/style").json()) == chosen_in(style)
    client.delete(f"/api/chat/{copy}")
    # SQLite gives the number of the last chat to the next one.
    again = new_chat(client)
    assert client.get(f"/api/chat/{again}/style").json()["temperature"] is None
    reply(client, again, content="Hi")
    assert engine.sampling["temperature"] == 0.7
    assert client.put(f"/api/chat/{chat}/style", json={"temperature": 9}).status_code == 422


def test_saved_instructions_keep_their_style(client: TestClient) -> None:
    preset = {"name": "Editor", "prompt": "Fix my text", "default_settings": {"temperature": 0.2}}
    made = client.post("/api/system-prompts/", json=preset).json()
    try:
        assert made["default_settings"]["temperature"] == 0.2
        wrong = {**preset, "name": "Wrong", "default_settings": {"shell": "rm"}}
        assert client.post("/api/system-prompts/", json=wrong).status_code == 422
    finally:
        client.delete(f"/api/system-prompts/{made['id']}")


def test_uses_the_models_of_lm_studio(
    client: TestClient, engine: FakeEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / ".lmstudio/models/acme/Borrowed-1B-GGUF/Borrowed-1B-Q4_0.gguf"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"GGUF" + b"x" * 99)
    file.with_name("mmproj-F16.gguf").write_bytes(b"GGUF")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    model = "lm-studio:/acme/Borrowed-1B-GGUF/Borrowed-1B-Q4_0.gguf"

    def ids() -> list[str]:
        return [one["id"] for one in client.get("/api/models/").json()]

    assert model in ids()
    # What lets it see pictures is found in LM Studio's folder too.
    assert client.get("/api/models/settings", params={"model": model}).json()["sees_pictures"]
    assert client.post("/api/models/load", json={"model": model, "force": True}).status_code == 200
    assert engine.model == model
    outside = "lm-studio:/../settings.json"
    assert client.post("/api/models/load", json={"model": outside}).status_code == 404
    # The files belong to another program.
    assert client.delete(f"/api/models/{model}").status_code == 409 and file.exists()
    folder = str(tmp_path / ".lmstudio/models")
    assert client.get("/api/system/settings").json()["lm_studio_path"] == folder
    try:
        client.patch("/api/system/settings", json={"models_dir": folder})
        assert ids() == ["acme/Borrowed-1B-GGUF/Borrowed-1B-Q4_0.gguf"]  # Not twice
        client.patch("/api/system/settings", json={"models_dir": None, "lm_studio": False})
        assert model not in ids()
    finally:
        client.patch("/api/system/settings", json={"models_dir": None, "lm_studio": True})


def test_attaches_files_and_keeps_them_when_editing(
    client: TestClient, engine: FakeEngine
) -> None:
    read = client.post("/api/files/read", params={"name": "notes.txt"}, content=b"Beans").json()
    assert (read["name"], read["text"]) == ("notes.txt", "Beans")
    refused = client.post("/api/files/read", params={"name": "a.bin"}, content=b"\0")
    assert refused.status_code == 422

    chat = new_chat(client)
    files = [{"name": "notes.txt", "text": "Beans"}]
    sent = reply(client, chat, content="What is it?", files=files)[0]["message"]
    assert sent["content"] == "What is it?"
    # The text needn't come back.
    assert sent["extra"]["files"] == [{"name": "notes.txt", "picture": False}]
    asked = '<file name="notes.txt">\nBeans\n</file>\n\nWhat is it?'
    assert engine.requests[-1][-1]["content"] == asked

    reply(client, chat, content="And now?", replace_from=sent["id"])
    assert engine.requests[-1][-1]["content"] == asked.replace("What is it?", "And now?")
    assert "*Attached: notes.txt*" in client.get(f"/api/chat/{chat}/export").text
    first = client.get(f"/api/chat/{chat}/messages").json()[0]["id"]
    reply(client, chat, content="Without", replace_from=first, files=[])
    assert engine.requests[-1][-1]["content"] == "Without"


def test_sends_pictures_to_models_that_see_them(client: TestClient, engine: FakeEngine) -> None:
    data = b"\x89PNG rest"
    picture = "data:image/png;base64," + base64.b64encode(data).decode()
    chat = new_chat(client)
    files = [{"name": "cat.png", "picture": picture}]
    sent = reply(client, chat, content="What is it?", files=files)[0]["message"]
    assert sent["extra"]["files"] == [{"name": "cat.png", "picture": True}]
    # A model that can't see still learns that there was one.
    assert engine.requests[-1][-1]["content"] == "[Picture: cat.png]\n\nWhat is it?"

    engine.sees_pictures = True
    reply(client, chat)
    first, text = engine.requests[-1][-1]["content"]
    assert first["image_url"]["url"] == picture and text["text"].endswith("What is it?")

    path = f"/api/chat/{chat}/messages/{sent['id']}/pictures/0"
    shown = client.get(path)
    assert shown.content == data and shown.headers["content-type"] == "image/png"
    assert client.get(path.replace("/0", "/1")).status_code == 404
    for bad in ("data:image/svg+xml;base64,PHN2Zz4=", "https://x.com/a.png", picture + "!"):
        body = {"content": "Hi", "files": [{"name": "a", "picture": bad}]}
        assert client.post(f"/api/chat/{chat}/reply", json=body).status_code == 422


def test_continues_and_edits_a_reply(client: TestClient, engine: FakeEngine) -> None:
    chat = new_chat(client)
    first = reply(client, chat, content="Hi")[-1]["message"]
    longer = reply(client, chat, continue_reply=True)[-1]["message"]
    assert longer["id"] == first["id"] and longer["content"] == first["content"] * 2
    last = engine.requests[-1][-1]
    assert (last["role"], last["content"]) == ("assistant", first["content"])

    path = f"/api/chat/{chat}/messages/{first['id']}"
    assert client.put(path, json={"content": "Sure:"}).json()["extra"]["edited"]
    reply(client, chat, continue_reply=True)
    assert engine.requests[-1][-1]["content"] == "Sure:"
    question = client.get(f"/api/chat/{chat}/messages").json()[0]["id"]
    assert client.put(path.replace(str(first["id"]), str(question)), json={"content": "x"}
                      ).status_code == 404
    empty = client.post(f"/api/chat/{new_chat(client)}/reply", json={"continue_reply": True})
    assert empty.status_code == 400


def test_copies_a_chat_up_to_a_message(client: TestClient) -> None:
    chat = new_chat(client)
    answer = reply(client, chat, content="One")[-1]["message"]
    reply(client, chat, content="Two")
    part = client.post(f"/api/chat/{chat}/copy", json={"until": answer["id"]}).json()
    messages = client.get(f"/api/chat/{part['id']}/messages").json()
    assert part["title"] == "One (copy)" and [m["content"] for m in messages][0] == "One"
    assert len(messages) == 2 and messages[0]["id"] != answer["id"] - 1
    whole = client.post(f"/api/chat/{chat}/copy", json={}).json()
    assert len(client.get(f"/api/chat/{whole['id']}/messages").json()) == 4
    assert len(client.get(f"/api/chat/{chat}/messages").json()) == 4


def test_adds_a_model_file(client: TestClient) -> None:
    where = {"name": "Mine-1B-Q4_0.gguf", "model": "Mine-1B-Q4_0.gguf"}
    folder = get_models_dir() / "added"
    assert client.post("/api/models/add", params=where, content=b"MZ").status_code == 422
    assert not (folder / "Mine-1B-Q4_0").exists()
    model = client.post("/api/models/add", params=where, content=b"GGUF" + b"x" * 99).json()["id"]
    try:
        assert model in [one["id"] for one in client.get("/api/models/").json()]
        assert client.post("/api/models/add", params=where, content=b"GGUF").status_code == 409
        assert [file.name for file in (folder / "Mine-1B-Q4_0").iterdir()] == [where["name"]]
    finally:
        client.delete(f"/api/models/{model}")


def test_searches_a_file_that_is_too_long(client: TestClient, engine: FakeEngine) -> None:
    engine.context = 4096
    chat = new_chat(client)
    text = "Rain fell again. " * 3000 + "\n\nThe password is BLUEBIRD.\n\n" + "Rain fell. " * 3000
    files = [{"name": "log.txt", "text": text}]
    done = reply(client, chat, content="What is the password?", files=files)[-1]["message"]
    assert done["extra"]["partly_read"] == ["log.txt"]
    sent = engine.requests[-1][-1]["content"]
    assert "BLUEBIRD" in sent and len(sent) < 4096 * 4
    # Later questions get their own parts, and what came before stays short.
    reply(client, chat, content="Tell me the password again.")
    first, *_, last = (m["content"] for m in engine.requests[-1] if m["role"] == "user")
    assert first == "[File: log.txt]\n\nWhat is the password?" and "BLUEBIRD" in last


def test_report_has_what_matters_and_no_chats(client: TestClient) -> None:
    reply(client, new_chat(client), content="A secret")
    text = client.post("/api/system/report").json()["text"]
    assert "tokens per second" in text and "Processor: " in text
    assert "secret" not in text and str(Path.home()) not in text


def test_folders_hold_chats_and_give_them_back(client: TestClient) -> None:
    folder = client.post("/api/folders/", json={"name": " Work "}).json()
    assert folder["name"] == "Work"
    assert client.post("/api/folders/", json={"name": " "}).status_code == 422
    chat = new_chat(client)
    path = f"/api/chat/{chat}"
    before = client.patch(path, json={"folder_id": folder["id"]}).json()
    assert before["folder_id"] == folder["id"]
    assert client.patch(path, json={"title": "Kept"}).json()["folder_id"] == folder["id"]
    assert client.patch(path, json={"folder_id": 999}).status_code == 404
    renamed = client.put(f"/api/folders/{folder['id']}", json={"name": "Home"}).json()
    assert renamed["name"] == "Home"
    client.delete(f"/api/folders/{folder['id']}")
    after = next(one for one in client.get("/api/chat/").json() if one["id"] == chat)
    assert after["folder_id"] is None and after["updated_at"] == before["updated_at"]
    assert client.get("/api/folders/").json() == []


def test_keeps_every_version_of_a_reply(client: TestClient, engine: FakeEngine) -> None:
    chat = new_chat(client)
    first = reply(client, chat, content="Hi")[-1]["message"]
    path = f"/api/chat/{chat}/messages/{first['id']}"
    client.put(path, json={"content": "First"})
    second = reply(client, chat)[-1]["message"]
    assert second["id"] == first["id"] and second["content"] == first["content"]
    assert (second["extra"]["versions"], second["extra"]["version"]) == (2, 1)
    assert "others" not in second["extra"] and "edited" not in second["extra"]
    assert engine.requests[-1][-1]["content"] == "Hi", "It must not see the old one"

    old = client.post(f"{path}/version", json={"version": 0}).json()
    assert (old["content"], old["extra"]["version"], old["extra"]["versions"]) == ("First", 0, 2)
    assert reply(client, chat)[-1]["message"]["extra"]["version"] == 2
    contents = [
        client.post(f"{path}/version", json={"version": at}).json()["content"] for at in range(3)
    ]
    assert contents == ["First", first["content"], first["content"]]
    assert client.post(f"{path}/version", json={"version": 3}).status_code == 404


def test_a_failed_retry_keeps_the_reply(client: TestClient, engine: FakeEngine) -> None:
    chat = new_chat(client)
    first = reply(client, chat, content="Hi")[-1]["message"]
    engine.max_messages = 0
    assert reply(client, chat)[-1]["type"] == "error"
    assert client.get(f"/api/chat/{chat}/messages").json()[-1]["content"] == first["content"]


def test_says_when_the_disk_is_full(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    chat = new_chat(client)
    real, left = AsyncSession.commit, 1  # Enough for the question

    async def commit(session: AsyncSession) -> None:
        nonlocal left
        if left == 0 and (session.new or session.dirty):
            full = sqlite3.OperationalError("database or disk is full")
            raise OperationalError("INSERT", {}, full)
        left = max(0, left - 1)
        await real(session)

    monkeypatch.setattr(AsyncSession, "commit", commit)
    last = reply(client, chat, content="Hi")[-1]
    assert last["type"] == "error" and "disk is full" in last["error"]
    response = client.post("/api/chat/", json={})
    assert response.status_code == 507 and "disk is full" in response.json()["detail"]


def test_externalizes_attachment_blobs_and_prunes_on_delete(client: TestClient) -> None:
    from database.db import get_database_path
    from utils.portable_paths import get_attachments_dir

    chat = new_chat(client)
    pic_data = b"\x89PNG fake image bytes"
    picture = "data:image/png;base64," + base64.b64encode(pic_data).decode()
    files = [
        {"name": "notes.txt", "text": "Secret blob text"},
        {"name": "dot.png", "picture": picture},
    ]
    sent = reply(client, chat, content="Check these", files=files)[0]["message"]
    assert sent["extra"]["files"] == [
        {"name": "notes.txt", "picture": False},
        {"name": "dot.png", "picture": True},
    ]
    # Verify raw file contents were not stored inline inside SQLite metadata JSON.
    with sqlite3.connect(get_database_path()) as conn:
        raw_meta = conn.execute(
            "SELECT metadata FROM messages WHERE id = ?", (sent["id"],)
        ).fetchone()[0]
    assert "Secret blob text" not in raw_meta
    assert base64.b64encode(pic_data).decode() not in raw_meta
    blobs = {file["blob"] for file in json.loads(raw_meta)["files"]}
    assert len(blobs) == 2
    for name in blobs:
        assert (get_attachments_dir() / name).is_file()

    # Copy shares blobs; deleting original keeps them until copy is deleted too.
    copied = client.post(f"/api/chat/{chat}/copy", json={}).json()["id"]
    assert client.delete(f"/api/chat/{chat}").status_code == 204
    for name in blobs:
        assert (get_attachments_dir() / name).is_file()
    copied_msg = client.get(f"/api/chat/{copied}/messages").json()[0]
    pic_resp = client.get(f"/api/chat/{copied}/messages/{copied_msg['id']}/pictures/1")
    assert pic_resp.status_code == 200 and pic_resp.content == pic_data

    assert client.delete(f"/api/chat/{copied}").status_code == 204
    for name in blobs:
        assert not (get_attachments_dir() / name).exists()


def test_short_chats_skip_count_tokens(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    async def count(_messages: Any) -> int:
        nonlocal calls
        calls += 1
        return 10

    engine.context = 8192
    monkeypatch.setattr(engine, "count_tokens", count)
    chat = new_chat(client)
    reply(client, chat, content="Hi")
    reply(client, chat, content="How are you?")
    assert calls == 0
