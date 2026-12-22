"""
Shortens long chats: the model sums up the older messages, and from then on sees the
summary in their place. The messages themselves stay in the chat.
"""
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Dict, List, Optional, Protocol, Tuple

from engine.runtime import EngineError
from engine.server import ContextFullError
from services import NO_THINKING

DEFAULT_PROMPT = """\
Summarize the conversation below, so that it can go on without the original messages.
Keep what the person wants, what was decided, facts, names, numbers, preferences, and \
questions that are still open. Keep code, commands and file names exactly as they are.
Leave out greetings and repetition. Write in the language of the conversation."""

KEEP_SHARE = 0.25  # How much of the trigger the newest messages may fill, word for word
WORTH_SHARE = 0.15  # Shortening less than this isn't worth the wait
MIN_PIECE = 400  # Characters


class CannotShorten(EngineError):
    """The chat can't be made shorter in a useful way."""


@dataclass(frozen=True)
class Turn:
    """One message, as the model gets it."""

    id: int
    role: str
    content: str
    pictures: Tuple[str, ...] = ()  # As data URLs

    def message(self) -> Dict[str, str]:
        return {"role": self.role, "content": self.content}

    def message_with_pictures(self) -> Dict[str, Any]:
        if not self.pictures:
            return self.message()
        images = [{"type": "image_url", "image_url": {"url": url}} for url in self.pictures]
        return {
            "role": self.role, "content": [*images, {"type": "text", "text": self.content}]
        }


class ChatEngine(Protocol):
    context: Optional[int]

    def chat(
        self, messages: List[Dict[str, Any]], sampling: Dict[str, Any]
    ) -> AsyncGenerator[Dict[str, Any], None]: ...


def trigger(context: int, share: float, tokens: Optional[int]) -> int:
    """The length in tokens at which a chat gets shortened. Leaves room for a reply."""
    room = min(1024, context // 8)
    return min(tokens if tokens else int(context * share), context - room)


def system_with(system: str, summary: Optional[str]) -> str:
    """The instructions with the summary, since every chat template has a place for those."""
    if not summary:
        return system
    note = f"Summary of the earlier part of this conversation:\n{summary}"
    return f"{system}\n\n{note}" if system else note


def split(turns: List[Turn], keep: int) -> Tuple[List[Turn], List[Turn]]:
    """
    Older turns to sum up, and the newest to keep word for word: about `keep` characters
    of them, and at least everything from the last question on.
    """
    start = None
    size = 0
    for index in range(len(turns) - 1, -1, -1):
        size += len(turns[index].content)
        if turns[index].role != "user":
            continue
        if start is not None and size > keep:
            break
        start = index
    start = start or 0
    return turns[:start], turns[start:]


async def _write(
    engine: ChatEngine, prompt: str, summary: Optional[str], piece: str, tokens: int
) -> str:
    earlier = f"<summary_so_far>\n{summary}\n</summary_so_far>\n\n" if summary else ""
    also = " Include what matters from the summary so far." if summary else ""
    request = (
        f"{prompt}\n\n{earlier}<conversation>\n{piece}\n</conversation>\n\n"
        f"Write only the summary, in at most {tokens // 2} words.{also}"
    )
    sampling = {
        "temperature": 0.3, "max_tokens": tokens,
        # Thinking would use up the space for the summary.
        **NO_THINKING,
    }
    text = ""
    pieces = engine.chat([{"role": "user", "content": request}], sampling)
    async with aclosing(pieces):
        async for part in pieces:
            text += part.get("text", "")
    return text.strip()


async def shorten(
    engine: ChatEngine,
    turns: List[Turn],
    earlier: Optional[str],
    prompt: str,
    characters_per_token: float,
) -> AsyncGenerator[Dict[str, Any], None]:
    """
    Sum up the turns, on top of the summary of what came before them. Yields {progress}
    from 0 to 1, then {summary}. Works in pieces when they don't fit the model at once.
    """
    context = engine.context or 4096
    room = max(128, min(1500, context // 6))
    names = {"user": "Person", "assistant": "Model"}
    text = "\n\n".join(f"{names.get(turn.role, turn.role)}: {turn.content}" for turn in turns)
    original = len(text) + len(earlier or "")
    size = max(MIN_PIECE, int(context * 0.55 * characters_per_token))
    summary, at = earlier, 0
    while at < len(text):
        yield {"progress": at / len(text)}
        # A small rest goes along with the last piece.
        end = len(text) if len(text) - at < size * 1.25 else at + size
        if end < len(text):
            # Rather not in the middle of a sentence.
            end = max(text.rfind("\n", at + size // 2, end) + 1, 0) or end
        try:
            written = await _write(engine, prompt, summary, text[at:end], room)
        except ContextFullError:
            size //= 2
            if size < MIN_PIECE:
                raise
            continue
        if not written:
            raise CannotShorten("The model didn't write a summary.")
        summary, at = written, end
    if not summary or len(summary) >= original:
        raise CannotShorten("This chat is still too short for that.")
    yield {"summary": summary}
