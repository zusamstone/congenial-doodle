"""
Reads the start of a GGUF file, which says how the model is built. That gives the
exact size of its conversation cache, which file size alone can't.
"""
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

# The model's shape comes before its vocabulary, so this is always enough.
HEADER_BYTES = 256 * 1024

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

    def value(self, kind: int) -> Any:
        if kind == _STRING:
            return self.text()
        if kind == _ARRAY:
            item, count = self.number("I"), self.number("Q")
            if count > len(self.data):
                raise EOFError
            if count > 10_000:
                self.skip_array(item, count)
                return None
            return [self.value(item) for _ in range(count)]
        return self.number(_NUMBERS[kind])


def read_metadata(data: bytes) -> Dict[str, Any]:
    """Read metadata facts from the start of a GGUF file, skipping oversized arrays."""
    reader = _Reader(data)
    found: Dict[str, Any] = {}
    try:
        if data[:4] != b"GGUF":
            return {}
        reader.position = 4
        if reader.number("I") < 2:
            return {}
        reader.number("Q")
        for _ in range(reader.number("Q")):
            key = reader.text()
            value = reader.value(reader.number("I"))
            if not key.startswith("tokenizer."):
                found[key] = value
    except (struct.error, EOFError, KeyError, RecursionError):
        pass
    return found


def _per_layer(value: Any, layers: int) -> List[int]:
    values = value if isinstance(value, list) else [value] * layers
    return [int(v) for v in values[:layers]]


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
