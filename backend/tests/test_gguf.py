import struct
from typing import Any

from hub.gguf import read_shape

GIB = 1024**3


def text(value: str) -> bytes:
    return struct.pack("<Q", len(value)) + value.encode()


def header(**facts: Any) -> bytes:
    """Build the start of a GGUF file, followed by a vocabulary that is cut off."""
    entries = [text("general.architecture") + struct.pack("<I", 8) + text(facts.pop("arch"))]
    arch = entries[0][-int.from_bytes(entries[0][32:40], "little") :].decode()
    for key, value in facts.items():
        name = text(f"{arch}.{key.replace('__', '.')}")
        if isinstance(value, tuple):
            body = struct.pack(f"<IIQ{len(value)}I", 9, 4, len(value), *value)
        elif isinstance(value, list):
            body = struct.pack("<IIQ", 9, 7, len(value)) + bytes(value)
        else:
            body = struct.pack("<II", 4, value)
        entries.append(name + body)
    tokens = text("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, 128_000)
    return b"GGUF" + struct.pack("<IQQ", 3, 1, len(entries) + 1) + b"".join(entries) + tokens


LLAMA = {
    "block_count": 32, "context_length": 131072, "embedding_length": 4096,
    "attention__head_count": 32, "attention__head_count_kv": 8,
}


def test_reads_the_exact_cache_size() -> None:
    shape = read_shape(header(arch="llama", **LLAMA))
    assert shape is not None
    assert (shape.layers, shape.trained_context) == (32, 131072)
    assert shape.cache_size(8192) == GIB


def test_layers_with_a_short_memory_take_less() -> None:
    window = {"attention__sliding_window": 1024}
    known = read_shape(header(arch="gemma3", **LLAMA, **window))
    stated = read_shape(
        header(
            arch="new-model", **LLAMA, **window,
            attention__sliding_window_pattern=[(i + 1) % 6 != 0 for i in range(32)],
        )
    )
    hybrid = read_shape(header(arch="qwen35", **LLAMA, full_attention_interval=4))
    assert known is not None and stated is not None and hybrid is not None
    assert known == stated
    # 5 of 32 layers remember everything. The others keep 1,024 tokens and a batch.
    assert known.cache_size(8192) == GIB * (5 * 8192 + 27 * 1536) // (32 * 8192)
    assert hybrid.cache_size(8192) == GIB // 4


def test_ignores_files_it_cannot_read() -> None:
    whole = header(arch="llama", **LLAMA)
    assert read_shape(b"") is None
    assert read_shape(b"not a model") is None
    assert read_shape(whole[:80]) is None
    assert read_shape(b"GGUF" + b"\xff" * 200) is None


def test_reads_shape_when_tokenizer_keys_come_first() -> None:
    entries = [
        text("general.architecture") + struct.pack("<I", 8) + text("yi"),
        text("tokenizer.ggml.model") + struct.pack("<I", 8) + text("llama"),
        text("tokenizer.chat_template") + struct.pack("<I", 8) + text("{{ messages }}"),
        text("yi.block_count") + struct.pack("<II", 4, 32),
        text("yi.context_length") + struct.pack("<II", 4, 131072),
        text("yi.embedding_length") + struct.pack("<II", 4, 4096),
        text("yi.attention.head_count") + struct.pack("<II", 4, 32),
        text("yi.attention.head_count_kv") + struct.pack("<II", 4, 8),
    ]
    data = b"GGUF" + struct.pack("<IQQ", 3, 1, len(entries)) + b"".join(entries)
    shape = read_shape(data)
    assert shape is not None
    assert (shape.layers, shape.trained_context) == (32, 131072)
    assert shape.cache_size(8192) == GIB


def test_skips_oversized_arrays_before_architecture_keys() -> None:
    big_array = struct.pack("<IIQ", 9, 0, 10_001) + b"\x00" * 10_001
    entries = [
        text("general.architecture") + struct.pack("<I", 8) + text("yi"),
        text("tokenizer.ggml.scores") + big_array,
        text("yi.block_count") + struct.pack("<II", 4, 32),
        text("yi.context_length") + struct.pack("<II", 4, 131072),
        text("yi.embedding_length") + struct.pack("<II", 4, 4096),
        text("yi.attention.head_count") + struct.pack("<II", 4, 32),
        text("yi.attention.head_count_kv") + struct.pack("<II", 4, 8),
    ]
    data = b"GGUF" + struct.pack("<IQQ", 3, 1, len(entries)) + b"".join(entries)
    shape = read_shape(data)
    assert shape is not None and shape.layers == 32


def test_counts_the_parameters_in_experts() -> None:
    # Qwen3 30B A3B: 48 layers of 128 experts, which is 28.99 of its 30.5 billion parameters.
    facts = {**LLAMA, "block_count": 48, "embedding_length": 2048, "expert_count": 128,
             "expert_feed_forward_length": 768}
    shape = read_shape(header(arch="qwen3moe", **facts))
    assert shape is not None and shape.expert_params == 28_991_029_248
    plain = read_shape(header(arch="llama", **LLAMA, feed_forward_length=14336))
    assert plain is not None and (plain.expert_params, plain.table_params) == (0, 0)
    # ggml-org/stories15M_MOE, built like Mixtral: its experts are as wide as a layer.
    old = {**LLAMA, "block_count": 6, "embedding_length": 288, "feed_forward_length": 768,
           "expert_count": 4}
    shape = read_shape(header(arch="llama", **old))
    assert shape is not None and shape.expert_params == 15_925_248


def test_counts_the_rows_of_a_lookup_table() -> None:
    facts = {**LLAMA, "embedding_length_per_layer_input": 128, "ple__head_vocab_sizes": (200, 100)}
    shape = read_shape(header(arch="qwen4exp", **facts))
    assert shape is not None and shape.table_params == 128 * 300
