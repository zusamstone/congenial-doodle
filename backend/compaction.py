"""
Shortens long chats: the model sums up the older messages, and from then on sees the
summary in their place. The messages themselves stay in the chat.
"""
import re
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Dict, List, Optional, Protocol, Tuple

from engine.runtime import EngineError
from engine.server import ContextFullError
from services import NO_THINKING

DEFAULT_PROMPT = """\
List the facts from the conversation below that are needed to go on with it later, one per line.
Keep every name, number, date and place, what the person wants, likes or must avoid, \
what was decided or ruled out, and questions that are still open. When something changed, \
write how it is now.
Copy code, commands and file names exactly, and say what they are for.
Don't retell the messages. Leave out greetings, repetition and general advice. \
Write in the language of the conversation."""

MERGE_PROMPT = """\
Shorten the notes below. Put lines about the same thing together. Where two lines disagree, \
the later one is right, so leave out the earlier one. Keep names, numbers, dates, decisions, \
preferences and open questions. Copy code, commands and file names exactly. \
Write in the language of the notes."""

KEEP_SHARE = 0.25  # How much of the trigger the newest messages may fill, word for word
WORTH_SHARE = 0.15  # Shortening less than this isn't worth the wait
MIN_PIECE = 400  # Characters
FULL = 1.5  # How far notes may outgrow the room for a summary before they are condensed
LONG_LINE = 200  # Characters, more than a note usually has
OWN_WORDS = 400  # Characters. Longer messages are mostly pasted, and full of other numbers.

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_CODE = re.compile(r"`[^`\n]+`")
_WORD = re.compile(r"[\w/.:-]*\w")


def _lacks(notes: str, sentence: str) -> bool:
    """Whether code, a number or a name of this sentence is missing in the notes."""
    words = _WORD.findall(sentence)
    # The first word has a capital anyway.
    exact = {word for word in words[1:] if word[0].isupper() and len(word) > 1}
    exact |= {word for word in words if any(character.isdigit() for character in word)}
    code = _CODE.findall(sentence)
    return not exact <= set(_WORD.findall(notes)) or any(part not in notes for part in code)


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
    note = (
        "Summary of the earlier part of this conversation. Where two parts of it disagree, "
        f"the later one is right:\n{summary}"
    )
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


def _whole(text: str) -> str:
    """Without the end that was cut off, since half a fact can be a wrong one."""
    text = text.strip()
    if "\n" in text:
        return text.rpartition("\n")[0].strip()
    sentences = _SENTENCE_END.split(text)
    return text if len(sentences) == 1 else text[: text.rindex(sentences[-1])].strip()


async def _ask(
    engine: ChatEngine, request: str, tokens: int
) -> AsyncGenerator[Dict[str, Any], None]:
    """Yields {share} of the longest answer that was written so far, then {text, cut}."""
    # Some models think even when asked not to. They get room for a little of that, or it
    # would use up the space for the summary. A piece of an answer is about one token.
    thinking = min(500, (engine.context or 4096) // 8)
    sampling = {
        "temperature": 0.3, "max_tokens": tokens + thinking, **NO_THINKING,
        "thinking_budget_tokens": thinking,
        "reasoning_budget_message": "\n\nThat is enough thinking. I will write it now.\n",
    }
    text, count, cut = "", 0, False
    pieces = engine.chat([{"role": "user", "content": request}], sampling)
    async with aclosing(pieces):
        async for part in pieces:
            cut = cut or part.get("stats", {}).get("cut", False)
            if part.get("text"):
                text += part["text"]
                count += 1
                if count >= tokens:
                    cut = True
                    break
                yield {"share": count / tokens}
    yield {"text": _whole(text) if cut else text.strip(), "cut": cut}


def _write(
    engine: ChatEngine, prompt: str, piece: str, tokens: int
) -> AsyncGenerator[Dict[str, Any], None]:
    request = (
        f"{prompt}\n\n<conversation>\n{piece}\n</conversation>\n\n"
        f"Write only the summary, in at most {tokens // 2} words."
    )
    return _ask(engine, request, tokens)


def _add(summary: Optional[str], written: str) -> str:
    """
    Put the summary of a piece below the one so far. The model doesn't get to see that one:
    small models then copy it and forget what is new.
    """
    # Small models can also get stuck and write the same lines again and again.
    lines = [line.rstrip() for text in (summary, written) if text for line in text.splitlines()]
    return "\n".join(dict.fromkeys(line for line in lines if line))


def _with_lost_facts(notes: str, condensed: str, longest: int) -> str:
    """
    Put back the lines whose code, numbers or names went missing, the newest first, as long
    as they fit. Of long lines, only the sentences that are concerned. They go in front,
    because the later one of two notes counts.
    """
    sentences = [
        part for line in notes.splitlines()
        for part in (_SENTENCE_END.split(line) if len(line) > LONG_LINE else [line])
    ]
    room, back = longest - len(condensed), []
    seen = condensed
    for sentence in reversed(sentences):
        if len(sentence) < room and _lacks(seen, sentence):
            back.append(sentence)
            seen += f"\n{sentence}"
            room -= len(sentence) + 1
    return "\n".join([*reversed(back), condensed])


def _left_out(messages: List[str], notes: str, longest: int) -> str:
    """
    What the person said in their own words, but the notes lack, as quotes. Small models
    often leave out a change, and then go on with how it was before.
    """
    quotes: List[str] = []
    for message in reversed(messages):
        if len(message) > OWN_WORDS:
            continue
        for sentence in reversed(_SENTENCE_END.split(" ".join(message.split()))):
            quote = f'- The person said: "{sentence}"'
            if sentence.endswith("?") or len(quote) >= longest or not _lacks(notes, sentence):
                continue
            quotes.append(quote)
            notes += f"\n{sentence}"
            longest -= len(quote) + 1
    return "\n".join(reversed(quotes))


def _newest(notes: str, longest: int) -> str:
    """The last lines that fit."""
    kept: List[str] = []
    room = longest
    for line in reversed(notes.splitlines()):
        room -= len(line) + 1
        if room < 0:
            break
        kept.append(line)
    return "\n".join(reversed(kept)) or notes[-longest:]


async def _condense(
    engine: ChatEngine, notes: str, tokens: int, characters_per_token: float
) -> AsyncGenerator[Dict[str, Any], None]:
    """Shorten notes that have grown too long. Yields {share}, then {text}."""
    longest = int(tokens * characters_per_token)
    request = (
        f"{MERGE_PROMPT}\n\n<notes>\n{notes}\n</notes>\n\n"
        f"Write only the notes, in at most {tokens // 2} words."
    )
    answer: Dict[str, Any] = {}
    # Room for as much as there is, since what is cut off at the end would be lost.
    async for answer in _ask(engine, request, int(len(notes) / characters_per_token) + 1):
        if "share" in answer:
            yield answer
    condensed = answer["text"]
    if answer["cut"] or not condensed or len(condensed) >= len(notes):
        condensed = notes  # It copied them, got stuck or wrote nothing
    else:
        condensed = _with_lost_facts(notes, condensed, longest)
    # The chat itself needs room too, however little the model managed to leave out.
    yield {"text": _newest(condensed, 2 * longest)}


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
    # With "Person:" in front of messages, small models go on in that style and retell them.
    tags = {"user": "person", "assistant": "answer"}
    text = ""
    said: List[Tuple[int, str]] = []  # Where the person's messages end, and what they say
    for turn in turns:
        text += "\n\n" if text else ""
        text += "<{0}>\n{1}\n</{0}>".format(tags.get(turn.role, turn.role), turn.content)
        if turn.role == "user":
            said.append((len(text), turn.content))
    original = len(text) + len(earlier or "")
    size = max(MIN_PIECE, int(context * 0.55 * characters_per_token))
    summary, at = earlier, 0
    while at < len(text):
        # A small rest goes along with the last piece.
        end = len(text) if len(text) - at < size * 1.25 else at + size
        if end < len(text):
            # Rather not in the middle of a sentence.
            end = max(text.rfind("\n", at + size // 2, end) + 1, 0) or end
        yield {"progress": at / len(text)}
        written = ""
        try:
            async with aclosing(_write(engine, prompt, text[at:end], room)) as answers:
                async for answer in answers:
                    if "share" in answer:
                        done = at + (end - at) * answer["share"]
                        yield {"progress": done / len(text)}
                    else:
                        written = answer["text"]
        except ContextFullError:
            size //= 2
            if size < MIN_PIECE:
                raise
            continue
        if not written:
            raise CannotShorten("The model didn't write a summary.")
        # In front of what the model wrote, because the later one of two notes counts.
        quotes = _left_out(
            [content for place, content in said if at < place <= end],
            _add(summary, written), int(room * characters_per_token / 3),
        )
        written = _add(quotes, written)
        notes = _add(summary, written)
        if summary and len(notes) > room * FULL * characters_per_token:
            # Only the older ones. The newest are kept as they were written.
            async with aclosing(
                _condense(engine, summary, room, characters_per_token)
            ) as answers:
                async for answer in answers:
                    if "text" in answer:
                        notes = _add(answer["text"], written)
        summary, at = notes, end
    if not summary or len(summary) >= original:
        raise CannotShorten("This chat is still too short for that.")
    yield {"summary": summary}
