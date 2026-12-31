"""
Decides who may use the graphics card.

A chat model and an image model rarely fit on one card together. So a job that needs the
card borrows it: the chat model makes room, the job runs, and the chat model comes back
with the settings it had, also when the job failed or was stopped. One job borrows at a
time and others wait in line. A reply is never cut off.
"""
import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable, Optional, Tuple

from loguru import logger

from engine.runtime import EngineError
from utils.hardware_detection import free_graphics_memory

FREE_TIMEOUT = 10  # Seconds for the driver to give back the memory of an ended program
_CHECK_EVERY = 0.1

# Ends the job and frees what it used. Returns a sentence for the person if it couldn't.
Release = Callable[[], Awaitable[Optional[str]]]
# Loads a chat model by its id and context.
Load = Callable[[str, Optional[int]], Awaitable[None]]


async def wait_for_memory(
    wanted: int, measure: Callable[[], Awaitable[Optional[int]]], timeout: float = FREE_TIMEOUT
) -> bool:
    """Wait until this much graphics memory is free. True as well if nobody can measure it."""
    deadline = asyncio.get_running_loop().time() + timeout
    while (free := await measure()) is not None and free < wanted:
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(_CHECK_EVERY * 3)
    return True


async def _measure() -> Optional[int]:
    return await asyncio.to_thread(free_graphics_memory)


class GraphicsCard:
    """Lends the graphics card to one job at a time, and brings the chat model back."""

    def __init__(self, engine: Callable[[], Any], load: Load) -> None:
        self._engine = engine
        self._load = load
        self._turn = asyncio.Lock()
        self._here = asyncio.Event()
        self._here.set()
        self._chats = 0  # Replies being written, including the pauses between their steps
        self._remembered: Optional[Tuple[str, Optional[int]]] = None
        self._returning: Optional["asyncio.Task[None]"] = None
        self.lent_to: Optional[str] = None
        self.problem: Optional[str] = None  # What went wrong the last time it came back

    async def returned(self) -> None:
        """Wait until nobody has borrowed the card."""
        while self.lent_to is not None:
            await self._here.wait()

    async def wait_to_load(self, model: Optional[str]) -> None:
        """
        Wait to load the model that the person chose, or to have none. That replaces the
        one that would have come back, so it isn't loaded for nothing.
        """
        if self._remembered and self._remembered[0] != model:
            self._remembered = None
        if model is not None:
            await self.returned()

    @asynccontextmanager
    async def chatting(self) -> AsyncIterator[None]:
        """Use the chat model, and keep it loaded until this ends."""
        await self.returned()
        self._chats += 1
        try:
            yield
        finally:
            self._chats -= 1

    @asynccontextmanager
    async def lend(self, to: str, release: Release, make_room: bool = True) -> AsyncIterator[None]:
        """
        Borrow the card for a whole batch of work. Afterwards `release` runs and the chat
        model comes back, both in the background, so that the result doesn't wait for it.
        """
        await self._turn.acquire()
        self.lent_to, self.problem = to, None
        self._here.clear()
        started = False
        try:
            await self._until_quiet()
            if make_room:
                await self._make_room()
            started = True
            yield
        finally:
            # Nothing here may wait: this also runs when the person pressed stop.
            self._returning = asyncio.create_task(self._take_back(release if started else None))

    async def _until_quiet(self) -> None:
        def busy() -> bool:
            engine = self._engine()
            loading = engine.status in ("installing", "loading")
            return bool(self._chats) or engine.is_replying() or loading

        while busy():  # noqa: ASYNC110 - the engine has no event for this
            await asyncio.sleep(_CHECK_EVERY)

    async def _make_room(self) -> None:
        engine = self._engine()
        while engine.status == "ready" and engine.model:
            before = await _measure()
            held = (engine.memory or {}).get("gpu", 0)
            self._remembered = (engine.model, engine.context)
            try:
                await engine.unload()
            except EngineError:
                # Another program's request got in first. It is not cut off either.
                await self._until_quiet()
                continue
            if before is not None and held:
                # Not all of it, because other programs also take and free some.
                if not await wait_for_memory(before + int(held * 0.8), _measure):
                    logger.warning("The graphics memory of the chat model isn't free yet")
            return

    async def _take_back(self, release: Optional[Release]) -> None:
        try:
            if release:
                try:
                    self.problem = await release()
                except Exception:
                    logger.exception("{} didn't give the graphics card back", self.lent_to)
                    self.problem = f"{self.lent_to} may still be using the graphics card."
            if self._remembered:
                model, context = self._remembered
                logger.info("Loading {} again", model)
                try:
                    await self._load(model, context)
                except Exception:
                    logger.exception("Couldn't load {} again", model)
                    self.problem = (
                        "Your chat model couldn't be loaded again. It gets another try with "
                        "your next message."
                    )
        finally:
            self._remembered = None
            self.lent_to = None
            self._here.set()
            self._turn.release()

    async def shutdown(self) -> None:
        """Stop bringing a model back, because the app closes."""
        self._remembered = None
        if self._returning and not self._returning.done():
            self._returning.cancel()
            await asyncio.wait([self._returning], timeout=5)
