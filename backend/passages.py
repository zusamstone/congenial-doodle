"""
Finds the parts of long files that a question is about, for files that don't fit in what
the model can look back on. Parts are ranked by the words they share with the question
(BM25), which needs no second model and works at once.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Set, Tuple

import attachments

PART = 900  # Characters, about a long paragraph
FILES_SHARE = 0.6  # How much of the conversation length files may fill
WHOLE_SHARE = 0.3  # How much of it whole files may fill when others are searched

_WORD = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]|\w+")


@dataclass(frozen=True)
class File:
    """A text file in the chat. An old one is behind a summary, so only searching finds it."""

    name: str
    text: str
    old: bool = False


def choose_whole(files: List[File], limit: int) -> Set[int]:
    """Which files, by index, the model gets as a whole. The others are searched."""
    sizes = {
        index: attachments.about_tokens(file.text)
        for index, file in enumerate(files) if not file.old
    }
    if sum(sizes.values()) <= limit * FILES_SHARE:
        return set(sizes)
    whole: Set[int] = set()
    room = limit * WHOLE_SHARE
    for index, size in sorted(sizes.items(), key=lambda item: item[1]):
        if size > room:
            break
        whole.add(index)
        room -= size
    return whole


def find(files: List[File], questions: List[str], budget: int) -> str:
    """
    The parts of these files that suit the newest of the questions best, in about `budget`
    tokens. An earlier question helps with one like "and why?".
    """
    parts = [
        (index, number, text)
        for index, file in enumerate(files)
        for number, text in enumerate(_split(file.text))
    ]
    wanted: Dict[str, float] = {}
    for weight, question in zip((1.0, 0.3), reversed(questions), strict=False):
        for word in _words(question):
            wanted[word] = max(weight, wanted.get(word, 0))
    scores = _score([text for _, _, text in parts], wanted)

    order = sorted(range(len(parts)), key=lambda at: -scores[at])
    if not any(scores):
        # Such as "Summarize this". Parts from all over say the most about the whole.
        parts_now = [at for at, part in enumerate(parts) if not files[part[0]].old]
        size = sum(attachments.about_tokens(parts[at][2]) for at in parts_now)
        order = parts_now[:: max(1, math.ceil(size / max(1, budget)))]
    chosen: List[int] = []
    for at in order:
        if any(scores) and not scores[at]:
            break
        size = attachments.about_tokens(parts[at][2])
        if size <= budget:
            chosen.append(at)
            budget -= size

    found: Dict[int, List[Tuple[int, str]]] = {}
    for at in sorted(chosen):
        index, number, text = parts[at]
        found.setdefault(index, []).append((number, text))
    return "\n\n".join(
        f'<parts_of_file name="{files[index].name}">\n{_join(some)}\n</parts_of_file>'
        for index, some in found.items()
    )


def _join(parts: List[Tuple[int, str]]) -> str:
    text = ""
    before = None
    for number, part in parts:
        if before is not None:
            text += "\n" if number == before + 1 else "\n[...]\n"
        text += part
        before = number
    return text


def _split(text: str) -> List[str]:
    """Parts of about the same size that end where a line or sentence does, if possible."""
    parts = []
    start = 0
    while start < len(text):
        end = min(len(text), start + PART)
        if end < len(text):
            for mark in ("\n\n", "\n", ". ", " "):
                at = text.rfind(mark, start + PART // 2, end)
                if at > 0:
                    end = at + len(mark)
                    break
        part = text[start:end].strip()
        if part:
            parts.append(part)
        start = end
    return parts


_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "did", "do", "does",
    "for", "from", "had", "has", "have", "he", "her", "him", "his", "how", "i", "if",
    "in", "into", "is", "it", "its", "me", "my", "no", "not", "of", "on", "or", "our",
    "say", "she", "so", "summarize", "summary", "tell", "that", "the", "their", "them",
    "then", "there", "these", "they", "this", "to", "us", "was", "we", "were", "what",
    "when", "where", "which", "who", "why", "will", "with", "would", "you", "your",
})


def _words(text: str) -> List[str]:
    """Words in lowercase without stopwords. Without its ending, a plural matches its singular."""
    return [
        word[:-1] if len(word) > 3 and word.endswith("s") else word
        for word in _WORD.findall(text.lower())
        if word not in _STOPWORDS
    ]


def _score(parts: List[str], wanted: Dict[str, float]) -> List[float]:
    counts = []
    lengths = []
    for part in parts:
        words = _words(part)
        lengths.append(len(words))
        counts.append(Counter(word for word in words if word in wanted))
    containing = Counter(word for count in counts for word in count)
    average = sum(lengths) / max(1, len(lengths)) or 1
    weights = {
        word: weight * math.log(1 + (len(parts) - some + 0.5) / (some + 0.5))
        for word, weight in wanted.items()
        if 0 < (some := containing[word]) <= len(parts)
    }
    scores = []
    for count, length in zip(counts, lengths, strict=True):
        scores.append(sum(
            weights[word] * times * 2.2 / (times + 1.2 * (0.25 + 0.75 * length / average))
            for word, times in count.items() if word in weights
        ))
    return scores
