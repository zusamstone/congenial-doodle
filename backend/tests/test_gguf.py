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


def fact(key: str, value: Any, kind: str = "") -> bytes:
    """One fact of a GGUF file: text, a whole number, or a 32-bit decimal number."""
    if isinstance(value, str):
        return text(key) + struct.pack("<I", 8) + text(value)
    if isinstance(value, bool):
        return text(key) + struct.pack("<I?", 7, value)
    if isinstance(value, float):
        return text(key) + struct.pack("<If", 6, value)
    return text(key) + struct.pack("<I" + (kind or "i"), 5 if not kind else 4, value)


def file_of(*facts: bytes, vocabulary: int = 0) -> bytes:
    """A GGUF file with these facts, and a vocabulary of this many words before the last."""
    entries = list(facts)
    if vocabulary:
        words = b"".join(text(f"w{number}") for number in range(vocabulary))
        tokens = text("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, vocabulary) + words
        entries.insert(len(entries) - 1, tokens)
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(entries)) + b"".join(entries)


CHAT = [
    fact("general.architecture", "llama"), fact("general.type", "model"),
    fact("llama.block_count", 32, "I"), fact("llama.context_length", 4096, "I"),
    fact("llama.embedding_length", 4096, "I"), fact("llama.attention.head_count", 32, "I"),
]


def test_finds_the_chat_format_behind_a_large_vocabulary(tmp_path: Any) -> None:
    from hub import gguf

    path = tmp_path / "model.gguf"
    template = fact("tokenizer.chat_template", "{{ messages }}")
    path.write_bytes(file_of(*CHAT, template, vocabulary=60_000))
    assert path.stat().st_size > gguf.HEADER_BYTES
    assert gguf.facts_of_file(path).has_chat_format is True
    path.write_bytes(file_of(*CHAT, fact("general.file_type", 15), vocabulary=60_000))
    assert gguf.facts_of_file(path).has_chat_format is False


def test_does_not_claim_a_chat_format_is_missing_from_a_file_it_cannot_finish(
    tmp_path: Any,
) -> None:
    from hub import gguf

    path = tmp_path / "model.gguf"
    whole = file_of(*CHAT, fact("tokenizer.chat_template", "{{ messages }}"), vocabulary=500)
    path.write_bytes(whole[:-40])
    assert gguf.facts_of_file(path).has_chat_format is None
    assert gguf.facts_of_file(tmp_path / "missing.gguf").has_chat_format is None


def test_reads_the_settings_a_models_maker_recommends(tmp_path: Any) -> None:
    from hub import gguf

    path = tmp_path / "model.gguf"
    path.write_bytes(file_of(
        *CHAT, fact("general.sampling.temp", 1.0), fact("general.sampling.top_k", 64),
        fact("general.sampling.top_p", 0.95), fact("general.sampling.min_p", 0.05),
        fact("general.sampling.penalty_repeat", 1.1), fact("general.sampling.mirostat", 0),
    ))
    assert gguf.facts_of_file(path).recommended == {
        "temperature": 1.0, "top_k": 64, "top_p": 0.95, "min_p": 0.05, "repeat_penalty": 1.1,
    }


def test_leaves_out_recommendations_that_make_no_sense(tmp_path: Any) -> None:
    from hub import gguf

    path = tmp_path / "model.gguf"
    path.write_bytes(file_of(
        *CHAT, fact("general.sampling.temp", 0.9), fact("general.sampling.top_k", -1),
        fact("general.sampling.top_p", "high"), fact("general.sampling.min_p", float("nan")),
    ))
    assert gguf.facts_of_file(path).recommended == {"temperature": 0.9}


def test_reads_a_changed_file_again(tmp_path: Any) -> None:
    from hub import gguf

    path = tmp_path / "model.gguf"
    path.write_bytes(file_of(*CHAT, fact("general.sampling.temp", 0.5)))
    assert gguf.facts_of_file(path).recommended == {"temperature": 0.5}
    path.write_bytes(file_of(*CHAT, fact("general.sampling.temp", 0.25), fact("a.b", 1)))
    assert gguf.facts_of_file(path).recommended == {"temperature": 0.25}


def purpose(tmp_path: Any, *facts: bytes, vocabulary: int = 0) -> Any:
    from hub import gguf

    path = tmp_path / "file.gguf"
    path.write_bytes(file_of(*facts, vocabulary=vocabulary))
    return gguf.purpose_of_file(path)


def test_tells_what_a_file_is_for(tmp_path: Any) -> None:
    from hub import gguf

    assert purpose(tmp_path, *CHAT) == gguf.CHAT
    # A vocabulary that is cut off hides nothing that matters here.
    assert purpose(tmp_path, *CHAT, fact("x.y", 1), vocabulary=60_000) == gguf.CHAT
    bert = [fact("general.architecture", "bert"), fact("bert.block_count", 12, "I"),
            fact("bert.context_length", 512, "I"), fact("bert.pooling_type", 2, "I")]
    assert purpose(tmp_path, *bert) == gguf.OTHER
    embedding = [*CHAT, fact("llama.pooling_type", 3, "I")]
    assert purpose(tmp_path, *embedding) == gguf.OTHER
    picture_maker = [fact("general.architecture", "flux"), fact("general.file_type", 15)]
    assert purpose(tmp_path, *picture_maker) == gguf.OTHER
    adapter = [CHAT[0], fact("general.type", "adapter"), *CHAT[2:]]
    assert purpose(tmp_path, *adapter) == gguf.OTHER
    sees = [fact("general.architecture", "clip"), fact("clip.has_vision_encoder", True)]
    assert purpose(tmp_path, *sees) == gguf.SEES
    old = [fact("general.architecture", "clip"), fact("clip.projector_type", "mlp")]
    assert purpose(tmp_path, *old) == gguf.SEES
    both = [*sees, fact("clip.has_audio_encoder", True)]
    assert purpose(tmp_path, *both) == gguf.SEES
    hears = [fact("general.architecture", "clip"), fact("clip.has_audio_encoder", True),
             fact("clip.has_vision_encoder", False)]
    assert purpose(tmp_path, *hears) == gguf.HEARS


def test_does_not_guess_what_an_unreadable_file_is_for(tmp_path: Any) -> None:
    from hub import gguf

    path = tmp_path / "file.gguf"
    path.write_bytes(b"x" * 100)
    assert gguf.purpose_of_file(path) is None
    path.write_bytes(file_of(*CHAT)[:60])
    assert gguf.purpose_of_file(path) is None
    assert gguf.purpose_of_file(tmp_path / "missing.gguf") is None
