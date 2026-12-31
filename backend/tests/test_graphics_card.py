import asyncio
from typing import Any, Optional

import pytest

import graphics_card
from engine.runtime import EngineError
from graphics_card import GraphicsCard
from hub.fit import GIB, room_for_pictures


class Engine:
    """Remembers what happened to it, in order."""

    def __init__(self) -> None:
        self.status, self.model, self.context = "ready", "chat", 8192
        self.memory: dict[str, int] = {"gpu": 4 * GIB}
        self.events: list[str] = []
        self.replying = False

    def is_replying(self) -> bool:
        return self.replying

    async def unload(self) -> None:
        if self.replying:
            raise EngineError("Stop the current reply first.")
        self.events.append("unload")
        self.status, self.model = "idle", None  # type: ignore[assignment]


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    monkeypatch.setattr(graphics_card, "free_graphics_memory", lambda: None)
    return Engine()


@pytest.fixture
def card(engine: Engine) -> GraphicsCard:
    async def load(model: str, context: Optional[int]) -> None:
        engine.events.append(f"load {model} {context}")
        engine.status, engine.model = "ready", model

    return GraphicsCard(lambda: engine, load)


def releasing(engine: Engine, problem: Optional[str] = None) -> Any:
    async def release() -> Optional[str]:
        engine.events.append("release")
        return problem

    return release


async def test_the_chat_model_leaves_and_comes_back(card: GraphicsCard, engine: Engine) -> None:
    async with card.lend("ComfyUI", releasing(engine)):
        assert card.lent_to == "ComfyUI" and engine.model is None
        engine.events.append("picture")
    await card.returned()
    assert engine.events == ["unload", "picture", "release", "load chat 8192"]
    assert card.lent_to is None and card.problem is None


async def test_it_comes_back_after_an_error_and_after_stop(
    card: GraphicsCard, engine: Engine
) -> None:
    with pytest.raises(ValueError):
        async with card.lend("ComfyUI", releasing(engine)):
            raise ValueError
    await card.returned()

    async def endless() -> None:
        async with card.lend("ComfyUI", releasing(engine)):
            await asyncio.sleep(60)

    job = asyncio.create_task(endless())
    while engine.model:  # noqa: ASYNC110
        await asyncio.sleep(0)
    job.cancel()
    await asyncio.wait([job])
    await card.returned()
    assert engine.events == ["unload", "release", "load chat 8192"] * 2


async def test_stop_while_a_reply_is_still_written(card: GraphicsCard, engine: Engine) -> None:
    async def borrow() -> None:
        async with card.lend("ComfyUI", releasing(engine)):
            engine.events.append("picture")

    async with card.chatting():
        job = asyncio.create_task(borrow())
        await asyncio.sleep(0.25)
        assert engine.events == []  # A reply is never cut off
        job.cancel()
        await asyncio.wait([job])
        await card.returned()
    # Nothing was started, so there is nothing to release or load.
    assert engine.events == [] and engine.model == "chat"


async def test_a_message_waits_for_the_chat_model(card: GraphicsCard, engine: Engine) -> None:
    async def reply() -> None:
        async with card.chatting():
            engine.events.append(f"reply by {engine.model}")

    async with card.lend("ComfyUI", releasing(engine)):
        message = asyncio.create_task(reply())
        await asyncio.sleep(0.05)
    await message
    assert engine.events[-2:] == ["load chat 8192", "reply by chat"]


async def test_jobs_wait_in_line(card: GraphicsCard, engine: Engine) -> None:
    async def job(name: str) -> None:
        async with card.lend(name, releasing(engine)):
            engine.events.append(f"{name} starts")
            await asyncio.sleep(0.02)
            engine.events.append(f"{name} ends")

    await asyncio.gather(job("a"), job("b"))
    await card.returned()
    jobs = [event for event in engine.events if event[:2] in ("a ", "b ")]
    assert jobs == ["a starts", "a ends", "b starts", "b ends"]


async def test_another_choice_replaces_the_model(card: GraphicsCard, engine: Engine) -> None:
    async with card.lend("ComfyUI", releasing(engine)):
        choice = asyncio.create_task(card.wait_to_load("other"))
        await asyncio.sleep(0)
        assert not choice.done()
    await choice
    # The route that asked loads the other model now.
    assert engine.events == ["unload", "release"]


async def test_says_what_went_wrong(engine: Engine) -> None:
    async def broken(_model: str, _context: Optional[int]) -> None:
        raise EngineError("No memory")

    card = GraphicsCard(lambda: engine, broken)
    async with card.lend("ComfyUI", releasing(engine)):
        pass
    await card.returned()
    assert card.problem and "couldn't be loaded again" in card.problem
    async with card.lend("ComfyUI", releasing(engine)):
        assert card.problem is None


async def test_another_programs_request_is_not_cut_off(
    card: GraphicsCard, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    unload = engine.unload

    async def just_too_late() -> None:
        monkeypatch.setattr(engine, "unload", unload)
        engine.replying = True
        asyncio.get_running_loop().call_later(0.2, setattr, engine, "replying", False)
        await unload()

    monkeypatch.setattr(engine, "unload", just_too_late)
    async with card.lend("ComfyUI", releasing(engine)):
        assert engine.events == ["unload"] and not engine.replying


async def test_waits_until_the_memory_is_free(
    card: GraphicsCard, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    free = iter([1 * GIB, 1 * GIB, 2 * GIB, 5 * GIB])
    monkeypatch.setattr(graphics_card, "free_graphics_memory", lambda: next(free))
    async with card.lend("ComfyUI", releasing(engine)):
        assert next(free, None) is None


def test_both_models_stay_only_with_plenty_of_room() -> None:
    assert room_for_pictures(0, None)  # It runs on the processor
    assert not room_for_pictures(4 * GIB, None)
    assert not room_for_pictures(4 * GIB, 6 * GIB)
    assert room_for_pictures(4 * GIB, 12 * GIB)
