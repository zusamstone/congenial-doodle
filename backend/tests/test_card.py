"""Who may use the engine and the graphics card, and when."""
import asyncio
from collections.abc import AsyncGenerator
from dataclasses import replace
from typing import Any

import pytest

import card as card_module
from card import GraphicsCard, Stopped, Turn
from engine.runtime import EngineError
from services import Services
from tests.test_api import FakeEngine
from utils.hardware_detection import GPUInfo, HardwareInfo


async def _wait_for(condition: Any) -> None:
    async with asyncio.timeout(3):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.005)


async def test_chats_go_first_and_the_rest_in_order() -> None:
    card = GraphicsCard()
    first = await card.take("app", "first")
    order: list[str] = []

    async def use(kind: Any, label: str) -> None:
        turn = await card.take(kind, label)
        order.append(label)
        turn.release()

    tasks = [
        asyncio.create_task(use(kind, label))
        for kind, label in (("job", "picture"), ("app", "editor"), ("chat", "chat"))
    ]
    await asyncio.sleep(0.01)
    assert [one["label"] for one in card.state()["waiting"]] == ["picture", "editor"]
    first.release()
    first.release()
    await asyncio.gather(*tasks)
    assert order == ["chat", "picture", "editor"]
    assert card.state() == {"card": None, "waiting": []}


async def test_giving_up_leaves_the_line() -> None:
    card = GraphicsCard()
    first = await card.take("chat", "reply")
    waiting = asyncio.create_task(card.take("app", "gone"))
    await asyncio.sleep(0)
    waiting.cancel()
    await asyncio.gather(waiting, return_exceptions=True)
    first.release()
    assert card.state() == {"card": None, "waiting": []}


async def test_another_model_waits_until_the_chat_is_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(card_module, "QUIET_SECONDS", 0.2)
    card = GraphicsCard()
    (await card.take("chat", "reply")).release()
    other = asyncio.create_task(card.take("app", "other model", replaces_model=lambda: True))
    await asyncio.sleep(0.05)
    assert not other.done()
    # An app that is fine with the loaded model doesn't have to wait for that.
    (await asyncio.wait_for(card.take("app", "same", replaces_model=lambda: False), 0.05)).release()
    # And the chat starts the wait again.
    (await card.take("chat", "reply")).release()
    await asyncio.sleep(0.17)
    assert not other.done()
    turn = await asyncio.wait_for(other, 1)
    assert card.holder is turn


async def test_stop_ends_long_work_but_never_a_chat() -> None:
    card = GraphicsCard()
    turn = await card.take("app", "editor")
    work = asyncio.create_task(turn.run(asyncio.sleep(60)))
    await asyncio.sleep(0)
    assert card.state()["card"]["can_stop"]
    card.stop()
    assert not card.state()["card"]["can_stop"]
    with pytest.raises(Stopped):
        await work
    turn.release()
    chat = await card.take("chat", "reply")
    card.stop()
    assert not chat.stopped.is_set()


async def test_stop_ends_a_stream_and_closes_it() -> None:
    card = GraphicsCard()
    turn = await card.take("app", "editor")
    closed = False

    async def endless() -> AsyncGenerator[bytes, None]:
        nonlocal closed
        try:
            while True:
                yield b"word "
                await asyncio.sleep(0.005)
        finally:
            closed = True

    pieces = endless()
    first = await anext(pieces)
    got = []
    async for piece in turn.stream(first, pieces):
        got.append(piece)
        if len(got) == 3:
            card.stop()
    await turn.end()
    assert closed and len(got) == 3 and card.holder is None


async def test_the_own_reply_has_to_be_stopped_first(monkeypatch: pytest.MonkeyPatch) -> None:
    card = GraphicsCard()
    real = card.take

    async def hurry(*args: Any, patience: float | None = None, **rest: Any) -> Turn:
        return await real(*args, patience=patience and 0.02, **rest)

    monkeypatch.setattr(card, "take", hurry)
    turn = await card.take("chat", "reply")
    with pytest.raises(EngineError, match="Stop the current reply"):
        async with card.turn_for_change("Loading"):
            pass
    turn.release()
    async with card.turn_for_change("Loading"):
        # A second choice waits for the first one, however long that takes.
        second = asyncio.create_task(card.turn_for_change("Loading").__aenter__())
        await asyncio.sleep(0.05)
        assert not second.done()
    await second


@pytest.fixture
def lending(monkeypatch: pytest.MonkeyPatch) -> tuple[Services, list[str]]:
    services = Services()
    engine = FakeEngine()
    services.engine = engine  # type: ignore[assignment]
    events: list[str] = []

    async def unload() -> None:
        events.append("unload")
        engine.status = "idle"

    async def load(_services: Any, _db: Any, model: str, *_: Any, **__: Any) -> None:
        events.append(f"load {model}")
        engine.model, engine.status = model, "ready"

    monkeypatch.setattr(engine, "unload", unload)
    monkeypatch.setattr("api.routes.models.load", load)
    return services, events


async def test_lending_brings_the_chat_model_back(lending: tuple[Services, list[str]]) -> None:
    services, events = lending

    async def release() -> None:
        events.append("release")

    async with services.lend_card("Making a picture", release=release):
        events.append("work")
    assert events == ["unload", "work"], "The result doesn't wait for the chat model"
    await _wait_for(lambda: services.card.holder is None)
    assert events == ["unload", "work", "release", "load acme/model.gguf"]

    async def broken() -> None:
        raise RuntimeError("The other program is gone")

    events.clear()
    with pytest.raises(ValueError):
        async with services.lend_card("Making a picture", release=broken):
            raise ValueError("out of memory")
    await _wait_for(lambda: services.card.holder is None)
    assert events == ["unload", "load acme/model.gguf"]


async def test_lending_does_not_load_what_nobody_wants(
    lending: tuple[Services, list[str]]
) -> None:
    services, events = lending
    async with services.lend_card("Making a picture"):
        chosen = asyncio.create_task(services.card.take("chat", "Loading", brings_model=True))
        await asyncio.sleep(0)
    (await chosen).release()
    async with services.lend_card("Reading a page", make_room=False):
        pass
    await _wait_for(lambda: services.card.holder is None)
    assert events == ["unload"]


async def test_lending_waits_for_the_memory(
    lending: tuple[Services, list[str]], monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo
) -> None:
    services, events = lending
    monkeypatch.setattr(services.engine, "memory", {"gpu": 4 * 2**30}, raising=False)
    free = [1 * 2**30, 1 * 2**30, 5 * 2**30]
    seen: list[int] = []

    def measure() -> HardwareInfo:
        seen.append(free[min(len(seen), len(free) - 1)])
        card = GPUInfo(name="RTX", vendor="NVIDIA", vram_total=8 * 2**30, vram_free=seen[-1])
        return replace(laptop, gpus=[card])

    monkeypatch.setattr("services.get_hardware_info", measure)
    async with services.lend_card("Making a picture"):
        assert seen == free
    await _wait_for(lambda: services.card.holder is None)

    events.clear()
    free[:] = [1 * 2**30]
    monkeypatch.setattr("services.MAKE_ROOM_SECONDS", 0)
    with pytest.raises(EngineError, match="didn't get its memory back"):
        async with services.lend_card("Making a picture"):
            events.append("work")
    await _wait_for(lambda: services.card.holder is None)
    assert events == ["unload", "load acme/model.gguf"]
