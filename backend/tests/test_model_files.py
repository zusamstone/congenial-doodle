"""Every model must load with what its file says it needs."""
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import library
from engine.runtime import EngineError
from engine.server import in_turns
from hub import fit
from tests.test_api import FakeEngine, chosen_in, client, engine, new_chat, reply  # noqa: F401
from tests.test_gguf import CHAT, fact, file_of
from utils.hardware_detection import HardwareInfo
from utils.portable_paths import get_models_dir

TEMPLATE = fact("tokenizer.chat_template", "{{ messages }}")


def model_file(name: str, *facts: bytes) -> str:
    """Put a model with these facts in the models folder, and return its id."""
    model = f"acme/{name}/{name}-1B-Q4_K_M.gguf"
    path = get_models_dir() / model
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(file_of(*facts))
    return model


@pytest.fixture
def roomy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("api.routes.models.memory_available", lambda: 60 * 2**30)


def test_never_asks_for_more_than_a_model_was_trained_for(
    client: TestClient, engine: FakeEngine, roomy: None  # noqa: F811
) -> None:
    model = model_file("short", *CHAT, TEMPLATE)  # Trained for 4,096 tokens
    where = {"params": {"model": model}}
    assert client.get("/api/models/settings", **where).json()["defaults"]["context"] == 4096
    assert client.post("/api/models/load", json={"model": model}).is_success
    assert engine.loaded_with[0] == 4096
    # Also when the person asked for more, such as before the file was replaced.
    client.put("/api/models/settings", json={"context": 32768}, **where)
    assert client.post("/api/models/load", json={"model": model}).is_success
    assert engine.loaded_with[0] == 4096
    client.put("/api/models/settings", json={"context": 2048}, **where)
    assert client.post("/api/models/load", json={"model": model}).is_success
    assert engine.loaded_with[0] == 2048


def test_uses_what_the_models_maker_recommends(
    client: TestClient, engine: FakeEngine, roomy: None  # noqa: F811
) -> None:
    model = model_file(
        "tuned", *CHAT, fact("general.sampling.temp", 1.0), fact("general.sampling.top_k", 64),
        TEMPLATE,
    )
    where = {"params": {"model": model}}
    shown = client.get("/api/models/settings", **where).json()
    assert shown["recommended"] == {"temperature": 1.0, "top_k": 64}
    assert shown["defaults"]["temperature"] == 1.0 and shown["defaults"]["top_p"] == 0.95
    assert client.post("/api/models/load", json={"model": model}).is_success
    reply(client, new_chat(client), content="Hi")
    # llama.cpp takes what isn't asked for from the file.
    assert engine.sampling == {"top_p": 0.95}

    client.put("/api/models/settings", json={"temperature": 0.2}, **where)
    reply(client, new_chat(client), content="Hi")
    assert engine.sampling == {"top_p": 0.95, "temperature": 0.2}


def test_uses_the_usual_settings_for_a_model_that_recommends_none(
    client: TestClient, engine: FakeEngine, roomy: None  # noqa: F811
) -> None:
    model = model_file("plain", *CHAT, TEMPLATE)
    shown = client.get("/api/models/settings", params={"model": model}).json()
    assert shown["recommended"] == {} and shown["defaults"]["temperature"] == 0.7
    assert client.post("/api/models/load", json={"model": model}).is_success
    reply(client, new_chat(client), content="Hi")
    assert engine.sampling == {"temperature": 0.7, "top_p": 0.95}


def test_says_when_a_file_has_no_chat_format(
    client: TestClient, engine: FakeEngine, roomy: None  # noqa: F811
) -> None:
    without = model_file("bare", *CHAT)
    shown = client.get("/api/models/settings", params={"model": without}).json()
    assert shown["chat_format"] is False
    known = model_file("formatted", *CHAT, TEMPLATE)
    shown = client.get("/api/models/settings", params={"model": known}).json()
    assert shown["chat_format"] is True


def test_only_lists_files_that_can_chat(tmp_path: Path, laptop: HardwareInfo) -> None:
    folder = tmp_path / "acme" / "mixed"
    folder.mkdir(parents=True)
    embedding = [*CHAT, fact("llama.pooling_type", 1, "I")]
    files = {
        "talker-Q4_0.gguf": file_of(*CHAT),
        "bge-small-Q4_0.gguf": file_of(*embedding),
        "flux-Q4_0.gguf": file_of(fact("general.architecture", "flux")),
        "vision-adapter.gguf": file_of(fact("general.architecture", "clip")),
        "unreadable-Q4_0.gguf": b"GGUF",
    }
    for name, content in files.items():
        (folder / name).write_bytes(content)
    found = library.list_models(tmp_path, laptop)
    assert [model["name"] for model in found] == ["talker-Q4_0", "unreadable-Q4_0"]


def test_a_file_for_sound_does_not_let_a_model_see(tmp_path: Path, laptop: HardwareInfo) -> None:
    folder = tmp_path / "acme" / "listener"
    folder.mkdir(parents=True)
    model = folder / "listener-Q4_0.gguf"
    model.write_bytes(file_of(*CHAT))
    sound = [fact("general.architecture", "clip"), fact("clip.has_audio_encoder", True)]
    (folder / "mmproj-audio-F16.gguf").write_bytes(file_of(*sound))
    assert library.projector_of(model, tmp_path) is None
    [listed] = library.list_models(tmp_path, laptop)
    assert listed["pictures"] is False and listed["size"] == model.stat().st_size

    sight = [fact("general.architecture", "clip"), fact("clip.has_vision_encoder", True)]
    (folder / "mmproj-vision-F16.gguf").write_bytes(file_of(*sight))
    assert library.projector_of(model, tmp_path) == folder / "mmproj-vision-F16.gguf"
    # Deleting the model takes both along.
    library.delete(tmp_path, model)
    assert not folder.exists()


def test_estimates_with_the_context_a_model_can_use() -> None:
    assert fit.usable_context(8192, None) == 8192
    from hub.gguf import Shape

    assert fit.usable_context(8192, Shape(12, 2048, 100)) == 2048
    assert fit.usable_context(1024, Shape(12, 2048, 100)) == 1024
    assert fit.usable_context(8192, Shape(12, None, 100)) == 8192


def said(role: str, content: Any, **more: Any) -> dict[str, Any]:
    return {"role": role, "content": content, **more}


def test_puts_messages_in_turns() -> None:
    """Gemma, Mistral and others refuse two messages in a row from the same side."""
    picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}
    messages = [
        said("system", "Be brief."),
        said("user", "One"),
        said("user", [picture, {"type": "text", "text": "Two"}]),
        said("assistant", "Three"),
        said("assistant", "Four", reasoning_content="Hm"),
    ]
    assert in_turns(messages) == [
        said("system", "Be brief."),
        said("user", [{"type": "text", "text": "One"}, picture, {"type": "text", "text": "Two"}]),
        said("assistant", "Three\n\nFour", reasoning_content="Hm"),
    ]
    alternating = [said("user", "a"), said("assistant", "b"), said("user", "c")]
    assert in_turns(alternating) == alternating
    assert in_turns([said("user", "a"), said("user", "b")]) == [said("user", "a\n\nb")]
    assert messages[1] == said("user", "One"), "The messages themselves were changed"


def test_keeps_every_use_of_a_tool_apart() -> None:
    """A model can use two tools at once, and each result belongs to one of them."""
    calls = [{"id": name, "type": "function", "function": {}} for name in ("a", "b")]
    messages = [
        said("user", "Read both"),
        said("assistant", "", tool_calls=calls),
        said("tool", "one", tool_call_id="a"),
        said("tool", "two", tool_call_id="b"),
        said("assistant", "Done."),
    ]
    assert in_turns(messages) == messages


def test_a_question_without_an_answer_does_not_block_the_chat(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The real engine gets them in turns. This checks that nothing is lost on the way."""
    chat = new_chat(client)
    answering = engine.chat

    async def broken(*_: Any) -> Any:
        raise EngineError("It broke")
        yield

    monkeypatch.setattr(engine, "chat", broken)
    assert reply(client, chat, content="One")[-1]["type"] == "error"
    monkeypatch.setattr(engine, "chat", answering)
    reply(client, chat, content="Two")
    assert engine.requests[-1] == [said("user", "One"), said("user", "Two")]
    assert in_turns(engine.requests[-1]) == [said("user", "One\n\nTwo")]


def test_a_chat_remembers_its_own_creativity_for_each_model(
    client: TestClient, engine: FakeEngine, roomy: None  # noqa: F811
) -> None:
    gemma = model_file("gemma", *CHAT, fact("general.sampling.temp", 1.0), TEMPLATE)
    other = model_file("other", *CHAT, TEMPLATE)
    first, second = new_chat(client), new_chat(client)
    assert client.post("/api/models/load", json={"model": gemma}).is_success
    for chat, chosen in ((first, 0.9), (second, 0.6)):
        style = {"temperature": chosen, "thinking": None, "max_tokens": None}
        saved = client.put(f"/api/chat/{chat}/style", params={"model": gemma}, json=style)
        assert chosen_in(saved.json()) == {"temperature": chosen}
    for chat, chosen in ((first, 0.9), (second, 0.6)):
        reply(client, chat, content="Hi")
        assert engine.sampling["temperature"] == chosen
        shown = client.get(f"/api/chat/{chat}/style", params={"model": gemma}).json()
        assert shown["temperature"] == chosen

    # Another model in the same chat keeps to its own settings.
    assert client.post("/api/models/load", json={"model": other}).is_success
    reply(client, first, content="Hi")
    assert engine.sampling["temperature"] == 0.7
    shown = client.get(f"/api/chat/{first}/style", params={"model": other}).json()
    assert chosen_in(shown) == {}
    # And gets its own in this chat, beside the first model's.
    style = {"temperature": 0.3, "thinking": "off", "max_tokens": None}
    client.put(f"/api/chat/{first}/style", params={"model": other}, json=style)
    reply(client, first, content="Hi")
    assert engine.sampling["temperature"] == 0.3
    shown = client.get(f"/api/chat/{first}/style", params={"model": gemma}).json()
    assert chosen_in(shown) == {"temperature": 0.9, "thinking": "off"}

    # Back to what the maker recommends, which the engine reads from the file.
    client.put(f"/api/chat/{first}/style", params={"model": gemma},
               json={"temperature": None, "thinking": None, "max_tokens": None})
    assert client.post("/api/models/load", json={"model": gemma}).is_success
    reply(client, first, content="Hi")
    assert "temperature" not in engine.sampling


def test_a_style_for_any_model_still_works(
    client: TestClient, engine: FakeEngine, roomy: None  # noqa: F811
) -> None:
    """As saved by earlier versions, and by saved instructions before a model is loaded."""
    model = model_file("any", *CHAT, TEMPLATE)
    chat = new_chat(client)
    style = {"temperature": 0.2, "thinking": None, "max_tokens": 300}
    wanted = chosen_in(style)
    assert chosen_in(client.put(f"/api/chat/{chat}/style", json=style).json()) == wanted
    assert client.post("/api/models/load", json={"model": model}).is_success
    shown = client.get(f"/api/chat/{chat}/style", params={"model": model}).json()
    assert chosen_in(shown) == wanted
    reply(client, chat, content="Hi")
    assert engine.sampling["temperature"] == 0.2 and engine.sampling["max_tokens"] == 300
    copy = client.post(f"/api/chat/{chat}/copy", json={}).json()["id"]
    copied = client.get(f"/api/chat/{copy}/style", params={"model": model}).json()
    assert chosen_in(copied) == wanted
