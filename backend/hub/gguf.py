"""
Reads the start of a GGUF file, which says how the model is built. That gives the
exact size of its conversation cache, which file size alone can't. It also says what the
file is for, how its maker wants it used, and whether it knows how to format a chat.
"""
import math
import mmap
import struct
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# The model's shape comes before its vocabulary, so this is always enough.
HEADER_BYTES = 256 * 1024
# The chat format comes after the vocabulary, which is a few megabytes at most.
FACTS_BYTES = 64 * 1024 * 1024

# What a file is for. Only the first can answer in a chat.
CHAT, SEES, HEARS, OTHER = "chat", "sees", "hears", "other"
_PROJECTORS = ("mmproj", "clip-vision", "clip-audio")
# The names llama.cpp uses in a file, the app's names, and the values the app accepts.
_RECOMMENDED = {
    "temp": ("temperature", 0, 2), "top_k": ("top_k", 0, 1000), "top_p": ("top_p", 1e-6, 1),
    "min_p": ("min_p", 0, 1), "penalty_repeat": ("repeat_penalty", 0.5, 2),
}

_NUMBERS = {
    0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d",
}
_STRING, _ARRAY = 8, 9
_CACHE_BYTES = 2  # The cache holds 16-bit numbers
_BATCH = 512  # llama.cpp keeps one batch on top of a sliding window

# Models where only every Nth layer remembers the whole conversation. The rest keep a
# short window. Newer files say so themselves. These are llama.cpp's defaults.
_WINDOW_PATTERNS = {
    "gemma2": 2, "gemma3": 6, "gemma3n": 5, "gpt-oss": 2, "cohere2": 4,
    "llama4": 4, "exaone4": 4, "olmo2": 4, "muse-glimmer": 4,
}


@dataclass(frozen=True)
class Shape:
    """What decides the size of a model's conversation cache."""

    layers: int
    trained_context: Optional[int]
    full_cells: int  # Numbers stored per token by layers that remember everything
    window_cells: int = 0  # The same, for layers that only remember a window
    window: int = 0
    # A mixture-of-experts model keeps most of its weights in experts, and a word needs
    # only a few of them. That many parameters are in experts.
    expert_params: int = 0
    # Parameters of a lookup table that the engine reads from the disk as it goes.
    table_params: int = 0
    # Layers that guess the next words, for the engine to check. Few models have them.
    guess_layers: int = 0

    def cache_size(self, context: int) -> int:
        """Bytes the conversation cache takes at a context length."""
        window = min(context, self.window + _BATCH)
        return _CACHE_BYTES * (self.full_cells * context + self.window_cells * window)


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.position = data, 0

    def number(self, kind: str) -> Any:
        value = struct.unpack_from("<" + kind, self.data, self.position)[0]
        self.position += struct.calcsize("<" + kind)
        return value

    def text(self) -> str:
        length = self.number("Q")
        end = self.position + length
        if end > len(self.data):
            raise EOFError
        value = self.data[self.position : end].decode("utf-8", "replace")
        self.position = end
        return value

    def skip_array(self, item: int, count: int) -> None:
        if item == _STRING:
            for _ in range(count):
                length = self.number("Q")
                end = self.position + length
                if end > len(self.data):
                    raise EOFError
                self.position = end
            return
        if item == _ARRAY:
            for _ in range(count):
                sub_item, sub_count = self.number("I"), self.number("Q")
                if sub_count > len(self.data):
                    raise EOFError
                self.skip_array(sub_item, sub_count)
            return
        width = struct.calcsize("<" + _NUMBERS[item])
        end = self.position + count * width
        if end > len(self.data):
            raise EOFError
        self.position = end

    def value(self, kind: int, keep_lists: bool = True) -> Any:
        if kind == _STRING:
            return self.text()
        if kind == _ARRAY:
            item, count = self.number("I"), self.number("Q")
            if count > len(self.data):
                raise EOFError
            if count > 10_000 or not keep_lists:
                self.skip_array(item, count)
                return None
            return [self.value(item) for _ in range(count)]
        return self.number(_NUMBERS[kind])


def _scan(data: Any) -> Tuple[Dict[str, Any], bool]:
    """
    The facts in the start of a GGUF file, without the vocabulary, and whether that was
    all of them. `data` is bytes, or a file that is mapped into memory.
    """
    reader = _Reader(data)
    found: Dict[str, Any] = {}
    try:
        if data[:4] != b"GGUF":
            return {}, False
        reader.position = 4
        if reader.number("I") < 2:
            return {}, False
        reader.number("Q")
        for _ in range(reader.number("Q")):
            key = reader.text()
            value = reader.value(reader.number("I"), not key.startswith("tokenizer."))
            found[key] = value
    except (struct.error, EOFError, KeyError, RecursionError):
        return found, False
    return found, True


def read_metadata(data: bytes) -> Dict[str, Any]:
    """Read metadata facts from the start of a GGUF file, skipping oversized arrays."""
    found, _ = _scan(data)
    return {key: value for key, value in found.items() if not key.startswith("tokenizer.")}


def _purpose(metadata: Dict[str, Any], complete: bool) -> Optional[str]:
    """What a file with these facts is for, or None when they don't say."""
    name = metadata.get("general.architecture")
    kind = metadata.get("general.type")
    if name == "clip" or kind in _PROJECTORS:
        hears = metadata.get("clip.has_audio_encoder") is True
        return HEARS if hears and metadata.get("clip.has_vision_encoder") is not True else SEES
    if not isinstance(name, str):
        return OTHER if metadata and complete else None
    # Such as an adapter. Files from before this fact existed are models.
    if kind not in (None, "model"):
        return OTHER
    # A model that turns text into numbers for searching can't write an answer.
    pooling = metadata.get(f"{name}.pooling_type")
    if (isinstance(pooling, int) and pooling > 0) or metadata.get(
        f"{name}.attention.causal"
    ) is False:
        return OTHER
    if f"{name}.block_count" in metadata and f"{name}.context_length" in metadata:
        return CHAT
    # Without those llama.cpp can't load it: a model that makes pictures or speech.
    return OTHER if complete else None


def _recommended(metadata: Dict[str, Any]) -> Dict[str, float]:
    found: Dict[str, float] = {}
    for theirs, (ours, least, most) in _RECOMMENDED.items():
        value = metadata.get(f"general.sampling.{theirs}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isnan(value) or not least <= value <= most:
            continue
        # They are stored with 32 bits, so 0.95 comes back as 0.949999988079071.
        found[ours] = int(value) if ours == "top_k" else round(float(value), 4)
    return found


@dataclass(frozen=True)
class Facts:
    """What a model file says about itself, besides its shape."""

    purpose: Optional[str] = None
    # None when the file couldn't be read far enough to say.
    has_chat_format: Optional[bool] = None
    chat_format: Optional[str] = None  # The Jinja template
    # The settings its maker recommends, which llama.cpp uses unless a reply asks for others
    recommended: Dict[str, float] = field(default_factory=dict)


def _facts(metadata: Dict[str, Any], complete: bool) -> Facts:
    template = metadata.get("tokenizer.chat_template")
    template = template if isinstance(template, str) and template.strip() else None
    return Facts(
        purpose=_purpose(metadata, complete),
        has_chat_format=True if template else False if complete else None,
        chat_format=template,
        recommended=_recommended(metadata),
    )


@lru_cache(maxsize=512)
def _facts_of(path: str, size: int, changed: int, most: int) -> Facts:
    try:
        with open(path, "rb") as file:
            if most <= HEADER_BYTES:
                return _facts(*_scan(file.read(most)))
            with mmap.mmap(file.fileno(), min(size, most), access=mmap.ACCESS_READ) as data:
                return _facts(*_scan(data))
    except (OSError, ValueError):
        return Facts()


def _cached(path: Path, most: int) -> Facts:
    try:
        stat = path.stat()
    except OSError:
        return Facts()
    # A file that was replaced, such as by a newer download, is read again.
    return _facts_of(str(path), stat.st_size, stat.st_mtime_ns, most)


def facts_of_file(path: Path) -> Facts:
    """
    Everything a model file says about itself. This reads past the vocabulary, which
    takes a moment the first time, so it is for one model and not for a whole list.
    """
    return _cached(path, FACTS_BYTES)


def purpose_of_file(path: Path) -> Optional[str]:
    """What a file is for, from its first part only. None when that doesn't say."""
    return _cached(path, HEADER_BYTES).purpose


def _per_layer(value: Any, layers: int) -> List[int]:
    values = value if isinstance(value, list) else [value] * layers
    return [int(v) for v in values[:layers]]


def _whole(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _expert_params(get: Any, layers: int) -> int:
    """
    Parameters in a model's experts: in every layer, each expert has three matrices
    between the model's width and its own. Checked against the tensors of Qwen3 30B,
    Qwen3.6 35B, Qwen4 35B, gpt-oss 20B and Gemma 4 26B, where it is right to 0.1%.
    """
    count = _whole(get("expert_count"))
    # Older models, such as Mixtral, give their experts the width of an ordinary layer.
    width = _whole(get("expert_feed_forward_length")) or _whole(get("feed_forward_length"))
    return layers * count * 3 * _whole(get("embedding_length")) * width


def _table_params(get: Any) -> int:
    """Parameters of the table that Qwen4 looks groups of tokens up in, one row for each."""
    rows = get("ple.head_vocab_sizes")
    if not isinstance(rows, list) or not all(_whole(row) for row in rows):
        return 0
    return _whole(get("embedding_length_per_layer_input")) * sum(rows)


def read_shape(data: bytes) -> Optional[Shape]:
    """Work out a model's shape from the start of its file, if it's all there."""
    metadata = read_metadata(data)
    name = metadata.get("general.architecture")
    get = lambda key: metadata.get(f"{name}.{key}")  # noqa: E731
    try:
        layers = int(get("block_count"))
        if not 0 < layers <= 10_000:
            return None
        heads = _per_layer(get("attention.head_count"), layers)
        cache_heads = _per_layer(get("attention.head_count_kv") or heads, layers)
        default_length = int(get("embedding_length")) // max(heads)
        lengths = int(get("attention.key_length") or default_length) + int(
            get("attention.value_length") or default_length
        )
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    cells = [count * lengths for count in cache_heads]

    # Hybrid models use a fixed, tiny memory in all but every Nth layer.
    interval = get("full_attention_interval")
    if isinstance(interval, int) and interval > 1:
        cells = [c if (i + 1) % interval == 0 else 0 for i, c in enumerate(cells)]

    window = get("attention.sliding_window")
    pattern = get("attention.sliding_window_pattern") or _WINDOW_PATTERNS.get(str(name))
    windowed = [False] * layers
    if isinstance(window, int) and window > 0:
        if isinstance(pattern, list) and len(pattern) >= layers:
            windowed = [bool(p) for p in pattern[:layers]]
        elif isinstance(pattern, int) and pattern > 1:
            windowed = [(i + 1) % pattern != 0 for i in range(layers)]
    trained = get("context_length")
    return Shape(
        expert_params=_expert_params(get, layers),
        table_params=_table_params(get),
        guess_layers=_whole(get("nextn_predict_layers")),
        layers=layers,
        trained_context=trained if isinstance(trained, int) and trained > 0 else None,
        full_cells=sum(c for c, w in zip(cells, windowed, strict=False) if not w),
        window_cells=sum(c for c, w in zip(cells, windowed, strict=False) if w),
        window=window if isinstance(window, int) else 0,
    )


def shape_of_file(path: Path) -> Optional[Shape]:
    try:
        with path.open("rb") as file:
            return read_shape(file.read(HEADER_BYTES))
    except OSError:
        return None
