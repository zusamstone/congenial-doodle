"""Engines that the person runs themselves: only on this PC, and each with what it obeys."""
import json
from typing import Any, Dict, List

import httpx
import pytest

from engine import outside
from engine.runtime import EngineError
from engine.server import Engine

OLLAMA = outside.Place("ollama", "http://127.0.0.1:11434")
BASALT = outside.Place("basalt", "http://127.0.0.1:8080")
OTHER = outside.Place("other", "http://127.0.0.1:8080")


class Fake:
    """An engine that answers what a test wrote down, and remembers what it was asked."""

    def __init__(self, answers: Dict[str, Any]) -> None:
        self.answers = answers
        self.asked: List[tuple[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append((request.url.path, json.loads(request.content or b"null")))
        if self.answers.get("down"):
            raise httpx.ConnectError("refused")
        answer = self.answers.get(request.url.path)
        if answer is None:
            return httpx.Response(404, json={"error": "not found"})
        if isinstance(answer, list):  # A reply, one line each
            text = "".join(json.dumps(line) + "\n" for line in answer)
            return httpx.Response(200, text=text)
        if isinstance(answer, str):
            return httpx.Response(200, text=answer)
        return httpx.Response(200, json=answer)

    def bodies(self, path: str) -> List[Any]:
        return [body for asked, body in self.asked if asked == path]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    engine = Fake({})
    real = outside.client

    def client(place: outside.Place) -> httpx.AsyncClient:
        made = real(place)
        return httpx.AsyncClient(
            transport=httpx.MockTransport(engine), base_url=made.base_url, headers=made.headers
        )

    monkeypatch.setattr(outside, "client", client)
    return engine


def test_takes_only_an_address_on_this_pc() -> None:
    assert outside.local_address("localhost:11434") == "http://127.0.0.1:11434"
    assert outside.local_address(" http://127.0.0.1:8080/v1/ ") == "http://127.0.0.1:8080"
    assert outside.local_address("http://[::1]:1234") == "http://[::1]:1234"
    elsewhere = [
        "http://192.168.1.20:11434", "http://example.com:8080", "https://127.0.0.1:8080",
        "http://127.0.0.1.example.com:80", "http://user:secret@127.0.0.1:8080",
        "http://127.0.0.1:8080/v1/chat?x=1", "http://127.0.0.1", "//server/share", "",
        "http://0.0.0.0:8080", "http://127.0.0.1:8080@example.com:9000",
    ]
    for address in elsewhere:
        with pytest.raises(ValueError):
            outside.local_address(address)


def test_does_not_follow_an_engine_to_another_address() -> None:
    assert outside.client(OLLAMA).follow_redirects is False
    assert outside.client(OLLAMA).trust_env is False
    assert "authorization" not in outside.client(OLLAMA).headers
    with_key = outside.Place("strata", "http://127.0.0.1:8080", "abc")
    assert outside.client(with_key).headers["authorization"] == "Bearer abc"


async def test_lists_the_models_and_says_why_there_are_none(fake: Fake) -> None:
    fake.answers["/v1/models"] = {"data": [{"id": "b"}, {"id": "a"}, {"id": "a"}]}
    assert await outside.models(OLLAMA) == ["a", "b"]
    fake.answers["/v1/models"] = "<html>Something else lives here</html>"
    with pytest.raises(EngineError, match="doesn't list models"):
        await outside.models(OLLAMA)
    fake.answers["down"] = True
    with pytest.raises(EngineError, match="Start Ollama first"):
        await outside.models(OLLAMA)


def test_sends_an_engine_only_the_settings_it_obeys() -> None:
    body = {
        "messages": [], "stream": True, "temperature": 0.3, "top_k": 20, "min_p": 0.1,
        "repeat_penalty": 1.1, "max_tokens": 99, "thinking_budget_tokens": 500,
        "reasoning_budget_message": "enough", "chat_template_kwargs": {"enable_thinking": True},
    }
    told = outside.Told()
    assert outside.request(OTHER, "outside:/m", body, told) == {
        "model": "m", "messages": [], "stream": True, "temperature": 0.3, "max_tokens": 99,
    }
    assert outside.request(BASALT, "outside:/m", body, told) == {
        "model": "m", "messages": [], "stream": True, "temperature": 0.3, "top_k": 20,
        "min_p": 0.1, "repetition_penalty": 1.1, "max_tokens": 99, "reasoning_effort": "low",
    }
    off = outside.request(BASALT, "outside:/m", {"reasoning_effort": "none"}, told)
    assert off["reasoning_effort"] == "none"


def test_what_the_interface_says_matches_what_is_sent() -> None:
    for kind in outside.KINDS.values():
        told = kind.describe()
        assert sorted(told["takes"] + told["ignores"]) == sorted(outside.SETTINGS)
        assert outside.COMMON <= set(told["takes"])
    assert outside.KINDS["ollama"].describe()["ignores"] == []
    assert "context" in outside.KINDS["basalt_ada"].describe()["ignores"]


async def test_chats_with_ollama_in_its_own_way(fake: Fake) -> None:
    fake.answers |= {
        "/v1/models": {"data": [{"id": "small:latest"}]},
        "/api/show": {
            "capabilities": ["completion", "vision", "thinking"],
            "model_info": {"qwen3.context_length": 40960},
        },
        "/api/chat": [
            {"message": {"content": "", "thinking": "Hm"}, "done": False},
            {"message": {"content": "Five"}, "done": False},
            {"message": {"content": "", "tool_calls": [
                {"id": "x1", "function": {"name": "read_file", "arguments": {"path": "a.txt"}}}
            ]}, "done": False},
            {"message": {"content": ""}, "done": True, "done_reason": "stop",
             "prompt_eval_count": 20, "eval_count": 10, "eval_duration": 500_000_000},
        ],
        "/api/ps": {"models": [
            {"name": "small:latest", "size": 1000, "size_vram": 600, "context_length": 8192}
        ]},
    }
    engine = Engine()
    await engine.use_outside("outside:/small:latest", OLLAMA, 8192)
    assert (engine.status, engine.context, engine.sees_pictures) == ("ready", 8192, True)
    assert engine.state()["outside"] == "Ollama"
    picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
    messages = [
        {"role": "user", "content": [picture, {"type": "text", "text": "What is this?"}]},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "function": {"name": "read_file", "arguments": '{"path": "b.txt"}'}}
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": "hello"},
    ]
    sampling = {"temperature": 0.2, "top_k": 20, "max_tokens": 50, "reasoning_effort": "none"}
    pieces = [piece async for piece in engine.chat(messages, sampling)]
    assert pieces == [
        {"thinking": "Hm"}, {"text": "Five"},
        {"stats": {"tokens": 10, "context_used": 30, "tokens_per_second": 20.0}},
        {"calls": [{"id": "x1", "name": "read_file", "arguments": '{"path": "a.txt"}'}]},
    ]
    sent = fake.bodies("/api/chat")[0]
    assert sent["options"] == {"temperature": 0.2, "top_k": 20, "num_predict": 50, "num_ctx": 8192}
    assert sent["think"] is False
    assert sent["messages"] == [
        {"role": "user", "content": "What is this?", "images": ["QUJD"]},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "b.txt"}}}
        ]},
        {"role": "tool", "content": "hello", "tool_name": "read_file"},
    ]
    # What the model really takes is read once a reply has made the engine load it.
    assert engine.memory == {"gpu": 600, "ram": 400, "gpu_layers": 0, "layers": 0}
    await engine.unload()
    assert fake.bodies("/api/generate") == [{"model": "small:latest", "keep_alive": 0}]
    assert engine.state()["outside"] is None and engine.status == "idle"


async def test_does_not_ask_a_model_to_think_that_cannot(fake: Fake) -> None:
    fake.answers |= {
        "/v1/models": {"data": [{"id": "plain"}]},
        "/api/show": {"capabilities": ["completion"], "model_info": {"x.context_length": 2048}},
        "/api/chat": [{"message": {"content": "Hi"}, "done": True}],
    }
    engine = Engine()
    await engine.use_outside("outside:/plain", OLLAMA, 8192)
    assert engine.context == 2048  # Never more than the model was trained for
    question = [{"role": "user", "content": "Hi"}]
    [_ async for _ in engine.chat(question, {"reasoning_effort": "none"})]
    assert "think" not in fake.bodies("/api/chat")[0]


async def test_reads_the_context_of_an_engine_that_tells_it(fake: Fake) -> None:
    fake.answers |= {
        "/v1/models": {"data": [{"id": "m"}]},
        "/props": {"default_generation_settings": {"n_ctx": 4096}, "modalities": {"vision": True}},
        "/apply-template": {"prompt": "<user>Hi"},
        "/tokenize": {"tokens": [1, 2, 3]},
        "/v1/chat/completions": (
            'data: {"choices":[{"delta":{"reasoning":"Hm"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n'
            'data: {"choices":[],"usage":{"completion_tokens":4,"total_tokens":9}}\n\n'
            "data: [DONE]\n\n"
        ),
    }
    engine = Engine()
    await engine.use_outside("outside:/m", BASALT, 8192)
    assert (engine.context, engine.sees_pictures) == (4096, True)
    assert await engine.count_tokens([{"role": "user", "content": "Hi"}]) == 3
    sampling = {"temperature": 0.5, "top_k": 30, "chat_template_kwargs": {"x": 1}}
    pieces = [piece async for piece in engine.chat([{"role": "user", "content": "Hi"}], sampling)]
    assert pieces[:2] == [{"thinking": "Hm"}, {"text": "Hi"}]
    assert pieces[2]["stats"]["tokens"] == 4 and pieces[2]["stats"]["tokens_per_second"]
    sent = fake.bodies("/v1/chat/completions")[0]
    assert sent["model"] == "m" and sent["top_k"] == 30 and "chat_template_kwargs" not in sent
    await engine.unload()
    assert fake.bodies("/api/generate") == []  # It can't be asked to unload


async def test_an_engine_that_tells_nothing_gets_the_usual_length(fake: Fake) -> None:
    fake.answers["/v1/models"] = {"data": [{"id": "m"}]}
    engine = Engine()
    await engine.use_outside("outside:/m", OTHER, 8192)
    assert (engine.context, engine.sees_pictures) == (8192, False)
    assert await engine.count_tokens([{"role": "user", "content": "x" * 300}]) == 100
    assert engine.idle_seconds() == 0  # Its memory isn't the app's to free
    with pytest.raises(EngineError, match="runs in the other engine"):
        await engine.forward(b"{}")


async def test_refuses_a_model_that_the_engine_no_longer_has(fake: Fake) -> None:
    fake.answers["/v1/models"] = {"data": [{"id": "m"}]}
    engine = Engine()
    with pytest.raises(EngineError, match="has no model called gone"):
        await engine.use_outside("outside:/gone", OLLAMA, 8192)
    assert engine.status == "error" and engine.state()["outside"] is None


def test_settings_refuse_an_engine_on_another_computer() -> None:
    from pydantic import ValidationError

    from services import AppSettings

    assert AppSettings().outside_place() is None
    chosen = AppSettings(outside_engine="ollama")
    assert chosen.outside_place() == OLLAMA
    moved = AppSettings(
        outside_engine="strata", outside_address="localhost:9000", outside_key=" k "
    )
    assert moved.outside_place() == outside.Place("strata", "http://127.0.0.1:9000", "k")
    with pytest.raises(ValidationError, match="Only an engine on this PC"):
        AppSettings(outside_engine="ollama", outside_address="http://10.0.0.5:11434")
    with pytest.raises(ValidationError):
        AppSettings(outside_engine="made-up")


async def test_lists_the_models_of_the_engine_beside_the_own(fake: Fake) -> None:
    from api.routes.models import outside_models
    from services import AppSettings

    fake.answers["/v1/models"] = {"data": [{"id": "qwen3:8b-q4_K_M"}]}
    assert await outside_models(AppSettings()) == []
    [model] = await outside_models(AppSettings(outside_engine="ollama"))
    assert (model["id"], model["outside"], model["fit"]) == (
        "outside:/qwen3:8b-q4_K_M", "Ollama", "unknown"
    )
    fake.answers["down"] = True  # An engine that isn't running takes nothing from the list
    assert await outside_models(AppSettings(outside_engine="ollama")) == []
