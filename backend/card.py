"""
Decides who may use the engine and the graphics card, one at a time.

Most PCs have room for one model. Without this, another app could replace the model in
the middle of a chat, and making a picture could start while a reply is being written.
Everything that uses or changes the loaded model takes a turn first, and keeps it until
it is done. The person's own chats go before everything that waits, and another app that
needs a different model waits until the person has stopped chatting for a while.
"""
import asyncio
import itertools
import time
from contextlib import asynccontextmanager
from typing import (
    Any,
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Dict,
    List,
    Literal,
    Optional,
    Tuple,
    TypeVar,
)

from fastapi import Request

from engine.runtime import EngineError

Kind = Literal["chat", "app", "job"]
QUIET_SECONDS = 120  # How long after a reply the person still counts as chatting
_ORDER: Dict[Kind, int] = {"chat": 0, "app": 1, "job": 1}
T = TypeVar("T")


class Stopped(EngineError):
    """The person stopped what was using the graphics card."""

    def __init__(self) -> None:
        super().__init__("This was stopped in Congenial Doodle.")


class Gone(Exception):
    """Whoever asked for this no longer waits for the answer."""


async def _unless(
    work: Awaitable[T], end: Coroutine[Any, Any, Any], reason: Callable[[], Exception]
) -> T:
    """Wait for the work, but cancel it and raise the reason when `end` comes first."""
    task = asyncio.ensure_future(work)
    ending = asyncio.ensure_future(end)
    try:
        await asyncio.wait({task, ending}, return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            return task.result()
        raise reason()
    finally:
        ending.cancel()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def unless_gone(connection: Request, work: Awaitable[T]) -> T:
    """Wait for the work, but give up on it when the one who asked closes the connection."""

    async def gone() -> None:
        while not await connection.is_disconnected():  # noqa: ASYNC110
            await asyncio.sleep(0.3)  # Starlette has nothing to wait for

    return await _unless(work, gone(), Gone)


class Turn:
    """The right to use the engine and the graphics card, until `release`."""

    def __init__(
        self, card: "GraphicsCard", kind: Kind, label: str, brings_model: bool = False,
        model: Optional[str] = None, replaces_model: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.kind = kind
        self.label = label
        self.model = model  # The one it asked for, for the interface
        self.brings_model = brings_model  # Whether it loads the model it needs, or unloads
        self.replaces_model = replaces_model  # Says whether it would take the chat's model away
        self.is_change = False  # Whether the person is changing the model, not chatting
        self.is_ending = False  # Whether it is only tidying up, which can't be stopped
        self.stopped = asyncio.Event()  # Set when the person wants it to end
        self._card = card
        self._pieces: Optional[AsyncGenerator[Any, None]] = None

    def release(self) -> None:
        """Let the next one go. Doing this again changes nothing."""
        self._card._release(self)

    async def run(self, work: Awaitable[T]) -> T:
        """Wait for something long, but give up on it when the person stops this turn."""
        return await _unless(work, self.stopped.wait(), Stopped)

    def stream(self, first: T, rest: AsyncGenerator[T, None]) -> AsyncGenerator[T, None]:
        """
        Pass on these pieces until the person stops this turn. `rest` must have given its
        first piece already, because Python doesn't tidy up a generator that never began.
        """
        self._pieces = rest

        async def pieces() -> AsyncGenerator[T, None]:
            yield first
            while True:
                try:
                    piece = await self.run(anext(rest))
                except (StopAsyncIteration, Stopped):
                    return
                yield piece

        return pieces()

    async def end(self) -> None:
        """Close what is being streamed, and let the next one go."""
        try:
            if self._pieces:
                await self._pieces.aclose()
        finally:
            self.release()


class GraphicsCard:
    """Hands out turns, the person's chats first, and the rest in the order they came."""

    def __init__(self) -> None:
        self.holder: Optional[Turn] = None
        self._line: List[Tuple[int, int, Turn, "asyncio.Future[None]"]] = []
        self._count = itertools.count()
        self._person_active = -float(QUIET_SECONDS)  # When the person last used the model
        self._later: Optional[asyncio.TimerHandle] = None

    def state(self) -> Dict[str, Any]:
        """Who has the turn, and which others wait for one, for the interface."""
        holder = self.holder
        return {
            "card": holder and {
                "kind": holder.kind,
                "label": holder.label,
                "model": holder.model,
                "can_stop": not (
                    holder.kind == "chat" or holder.is_ending or holder.stopped.is_set()
                ),
            },
            "waiting": [
                {"kind": turn.kind, "label": turn.label, "model": turn.model}
                for _, _, turn, _ in self._line if turn.kind != "chat"
            ],
        }

    def is_model_wanted(self) -> bool:
        """Whether the person waits with a model of their own, so no other one is needed."""
        return any(turn.brings_model and turn.kind == "chat" for _, _, turn, _ in self._line)

    async def take(
        self, kind: Kind, label: str, brings_model: bool = False, model: Optional[str] = None,
        replaces_model: Optional[Callable[[], bool]] = None, patience: Optional[float] = None,
    ) -> Turn:
        """
        Wait for a turn. Whoever gets it must release it. While `replaces_model` says yes, it
        only comes once the person has stopped chatting. Raises TimeoutError when it takes
        longer than `patience` seconds.
        """
        turn = Turn(self, kind, label, brings_model, model, replaces_model)
        ready: "asyncio.Future[None]" = asyncio.get_running_loop().create_future()
        place = (_ORDER[kind], next(self._count), turn, ready)
        self._line.append(place)
        self._line.sort(key=lambda one: one[:2])
        self._hand_out()
        try:
            await asyncio.wait_for(ready, patience)
        except BaseException:
            if place in self._line:
                self._line.remove(place)
            turn.release()  # It may have come at the same moment
            raise
        return turn

    @asynccontextmanager
    async def turn_for_change(self, label: str) -> AsyncIterator[Turn]:
        """
        A turn for when the person changes the loaded model. It waits for other apps and
        jobs, but the person's own reply is theirs to stop first.
        """
        holder = self.holder
        replying = holder is not None and holder.kind == "chat" and not holder.is_change
        try:
            turn = await self.take("chat", label, True, patience=2 if replying else None)
        except TimeoutError as error:
            raise EngineError("Stop the current reply before changing the loaded model.") from error
        turn.is_change = True
        try:
            yield turn
        finally:
            turn.release()

    def stop(self) -> None:
        """Ask another app or a job to end. A chat has its own Stop button."""
        if self.holder and self.holder.kind != "chat":
            self.holder.stopped.set()

    def _release(self, turn: Turn) -> None:
        if self.holder is not turn:
            return
        self.holder = None
        if turn.kind != "app":
            self._person_active = time.monotonic()
        self._hand_out()

    def _hand_out(self) -> None:
        """Give the turn to the first in line who may have it now."""
        if self._later:
            self._later.cancel()
            self._later = None
        if self.holder:
            return
        quiet_in = self._person_active + QUIET_SECONDS - time.monotonic()
        for place in self._line:
            _, _, turn, ready = place
            if ready.done():  # It gave up, and is about to leave the line
                continue
            if quiet_in > 0 and turn.replaces_model and turn.replaces_model():
                continue
            self._line.remove(place)
            self.holder = turn
            ready.set_result(None)
            return
        if self._line and quiet_in > 0:
            self._later = asyncio.get_running_loop().call_later(quiet_in + 0.01, self._hand_out)
