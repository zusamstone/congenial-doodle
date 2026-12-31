"""
What other apps ask of the models: the requests that run right now, and a log of those
that ended. Nothing is stored unless the person turned that on, because the text of a
request can be private.
"""
import asyncio
import itertools
import json
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Literal, Optional

from loguru import logger
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from utils.portable_paths import get_logs_dir

Record = Literal["off", "requests", "text"]

MAX_LOG = 10 * 2**20
MAX_TEXT = 20_000  # Characters of one question or answer
MAX_BODY = 64 * 2**20  # Of a request or an answer that is looked at. Pictures make them long
SHOWN = 200

# What common libraries call themselves, which says little to a person.
_LIBRARIES = {
    "openai/python": "A Python program", "asyncopenai/python": "A Python program",
    "python-requests": "A Python program", "python-httpx": "A Python program",
    "python": "A Python program", "aiohttp": "A Python program",
    "openai/js": "A JavaScript program", "node": "A JavaScript program",
    "node-fetch": "A JavaScript program", "axios": "A JavaScript program",
    "undici": "A JavaScript program", "mozilla": "A web app",
}


def app_name(headers: Headers) -> str:
    """The name of the app that asks, as far as it says so."""
    # Many AI programs introduce themselves this way, as OpenRouter asks them to.
    if title := headers.get("x-title", "").strip():
        return title[:60]
    agent = headers.get("user-agent", "").strip().lower()
    for start in (" ".join(agent.split()[:1]), agent.split("/")[0]):
        if start in _LIBRARIES:
            return _LIBRARIES[start]
    return headers.get("user-agent", "").split("/")[0].strip()[:60] or "An app"


def _cut(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n[The rest was left out.]"


def _plain(content: Any) -> str:
    """The text of a message, whose content can also be a list of parts."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = [part for part in content if isinstance(part, dict)]
    return "\n".join(
        str(part["text"]) if "text" in part else "[Something other than text]" for part in parts
    )


@dataclass
class Asked:
    """One request from another app."""

    id: int
    app: str
    path: str
    started: float
    model: Optional[str] = None
    waiting: bool = False  # Whether others use the model first
    writing: bool = False  # Whether the answer has begun
    question: str = ""
    keep_text: bool = False
    answer: List[str] = field(default_factory=list)
    tokens: Optional[int] = None
    error: Optional[str] = None

    def read_question(self, body: bytes) -> None:
        try:
            asked = json.loads(body)
            self.model = str(asked["model"])[:200] if asked.get("model") else None
            if self.keep_text:
                last = [m for m in asked["messages"] if m.get("role") == "user"][-1]
                self.question = _cut(_plain(last.get("content")))
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            pass  # The route says what is wrong with it

    def read_answer(self, data: bytes) -> None:
        """Take what matters from an answer, or from one piece of a streamed one."""
        try:
            part = json.loads(data)
            problem = part.get("error") or part.get("detail")
            if problem:
                text = problem.get("message") if isinstance(problem, dict) else problem
                self.error = str(text)[:500]
            used = part.get("usage") or {}
            # Without being asked for the usage, a stream only has llama.cpp's own count.
            timed = part.get("timings") or {}
            self.tokens = (
                used.get("completion_tokens") or timed.get("predicted_n") or self.tokens
            )
            if self.keep_text:
                for choice in part.get("choices") or []:
                    said = choice.get("message") or choice.get("delta") or {}
                    self.answer.append(_plain(said.get("content")))
        except (ValueError, TypeError, AttributeError):
            pass

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "app": self.app, "path": self.path, "model": self.model,
            "waiting": self.waiting, "writing": self.writing,
            "seconds": round(time.time() - self.started, 1),
        }


class ServerLog:
    """The requests that run now, and the file with those that ended."""

    def __init__(self) -> None:
        self.record: Record = "off"
        self.current: Dict[int, Asked] = {}
        self._ids = itertools.count(1)
        self._lock = asyncio.Lock()

    @property
    def path(self) -> Path:
        return get_logs_dir() / "local-server.jsonl"

    def size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def begin(self, app: str, path: str) -> Asked:
        asked = Asked(
            next(self._ids), app, path, time.time(), keep_text=self.record == "text"
        )
        self.current[asked.id] = asked
        return asked

    async def end(self, asked: Asked, status: Optional[int], stopped: bool) -> None:
        self.current.pop(asked.id, None)
        # As it is set now, so that turning it off also counts for what still ran.
        if self.record == "off":
            return
        entry: Dict[str, Any] = {
            "time": round(asked.started, 3),
            "seconds": round(time.time() - asked.started, 1),
            "app": asked.app, "path": asked.path, "model": asked.model, "status": status,
            "stopped": stopped, "tokens": asked.tokens, "error": asked.error,
        }
        if asked.keep_text and self.record == "text":
            entry |= {"question": asked.question, "answer": _cut("".join(asked.answer))}
        async with self._lock:
            try:
                await asyncio.to_thread(self._write, entry)
            except OSError as error:
                logger.warning("Couldn't write the server's log: {}", error)

    def _write(self, entry: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if self.size() > MAX_LOG:
            # The newer half stays. Its first line is most likely cut, so it goes too.
            kept = self.path.read_bytes()[-MAX_LOG // 2 :].split(b"\n", 1)[-1]
            shorter = self.path.with_suffix(".tmp")
            shorter.write_bytes(kept)
            shorter.replace(self.path)

    def _read(self) -> List[Dict[str, Any]]:
        try:
            with self.path.open(encoding="utf-8", errors="replace") as file:
                lines = deque(file, SHOWN)
        except FileNotFoundError:
            return []
        found = []
        for line in lines:
            try:
                found.append(json.loads(line))
            except ValueError:
                continue  # Cut off by a crash
        return found[::-1]

    async def entries(self) -> List[Dict[str, Any]]:
        """The newest requests in the log, the newest first."""
        async with self._lock:
            return await asyncio.to_thread(self._read)

    async def clear(self) -> None:
        """Delete everything that was recorded, and the text of what still runs."""
        for asked in self.current.values():
            asked.keep_text, asked.question, asked.answer = False, "", []
        async with self._lock:
            for path in (self.path, self.path.with_suffix(".tmp")):
                await asyncio.to_thread(path.unlink, missing_ok=True)


server_log = ServerLog()


@contextmanager
def waiting(scope: Scope) -> Iterator[None]:
    """Show a request as waiting for its turn for as long as this lasts."""
    asked: Optional[Asked] = scope.get("asked")
    if asked:
        asked.waiting = True
    try:
        yield
    finally:
        if asked:
            asked.waiting = False


class Watched:
    """Notes what other apps ask at /v1, without changing anything about it."""

    def __init__(self, app: ASGIApp, is_on: Callable[[], bool]) -> None:
        self.app = app
        self.is_on = is_on

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http" or not scope["path"].startswith("/v1/") or not self.is_on()
        ):
            await self.app(scope, receive, send)
            return
        asked = server_log.begin(app_name(Headers(scope=scope)), scope["path"][:200])
        scope["asked"] = asked
        body, rest = bytearray(), bytearray()
        streamed = done = left = False
        status: Optional[int] = None

        async def watched_receive() -> Message:
            nonlocal left
            message = await receive()
            if message["type"] == "http.disconnect":
                left = left or not done
            elif message["type"] == "http.request" and len(body) < MAX_BODY:
                body.extend(message.get("body", b""))
                if not message.get("more_body"):
                    asked.read_question(bytes(body))
                    body.clear()
            return message

        async def watched_send(message: Message) -> None:
            nonlocal streamed, done, status
            if message["type"] == "http.response.start":
                status = message["status"]
                kind = Headers(raw=message.get("headers", [])).get("content-type", "")
                streamed = kind.startswith("text/event-stream")
            elif message["type"] == "http.response.body":
                asked.writing = True
                rest.extend(message.get("body", b""))
                done = not message.get("more_body")
                if streamed:
                    *lines, last = bytes(rest).split(b"\n")
                    rest[:] = last
                    for line in lines:
                        if line.startswith(b"data: {"):
                            asked.read_answer(line[6:])
                elif done:
                    asked.read_answer(bytes(rest))
            await send(message)

        try:
            await self.app(scope, watched_receive, watched_send)
        finally:
            # Shielded, because stopping the server cancels what still runs.
            await asyncio.shield(server_log.end(asked, status, stopped=left or not done))
