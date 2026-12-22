from dataclasses import replace

import pytest

from hub import fit
from hub.client import group_variants
from utils.hardware_detection import HardwareInfo


def variants(hardware: HardwareInfo, params: float, sizes: dict[str, float]) -> list[fit.Variant]:
    return [
        fit.Variant(q, q, int(gb * 1e9), [], fit.verdict(int(gb * 1e9), hardware, int(params)))
        for q, gb in sizes.items()
    ]


@pytest.mark.parametrize(
    ("name", "quant", "bits"),
    [
        ("Qwen3-8B-Q4_K_M.gguf", "Q4_K_M", 4),
        ("gemma-UD-IQ2_XXS.gguf", "UD-IQ2_XXS", 2),
        ("folder/Model-7B.f16.gguf", "F16", 16),
        ("gpt-oss-20b-mxfp4.gguf", "MXFP4", 4),
        ("model.gguf", None, None),
    ],
)
def test_reads_the_quantization(name: str, quant: str | None, bits: int | None) -> None:
    assert fit.quant_of(name) == quant
    assert fit.bits_of(fit.quant_of(name)) == bits


@pytest.mark.parametrize(
    ("name", "params"),
    [("a/Qwen3-8B-GGUF", 8e9), ("a/Mixtral-8x7B", 56e9), ("a/gemma-270m-it", 270e6),
     ("a/Llama-3.2-1.5B", 1.5e9), ("a/phi-4", None)],
)
def test_reads_the_size_from_a_name(name: str, params: float | None) -> None:
    assert fit.params_from_name(name) == params


def test_verdicts(laptop: HardwareInfo) -> None:
    assert fit.verdict(int(4.9e9), laptop, int(8e9)) == fit.GPU
    assert fit.verdict(int(12e9), laptop, int(20e9)) == fit.PARTIAL
    assert fit.verdict(int(40e9), laptop, int(70e9)) == fit.TOO_BIG
    assert fit.verdict(int(4.9e9), replace(laptop, gpus=[]), int(8e9)) == fit.CPU
    assert fit.verdict(None, laptop) == fit.UNKNOWN


def test_recommends_the_best_version_that_fits_the_graphics_card(laptop: HardwareInfo) -> None:
    sizes = {"Q2_K": 3.2, "Q4_K_M": 4.9, "Q5_K_M": 5.7, "Q8_0": 8.5, "F16": 16}
    best = fit.recommend(variants(laptop, 8e9, sizes), int(8e9))
    assert best is not None and best.quant == "Q5_K_M"


def test_recommends_q4_when_nothing_fits_the_graphics_card(laptop: HardwareInfo) -> None:
    sizes = {"Q3_K_M": 9.6, "Q4_K_S": 11.4, "Q4_K_M": 12.0, "Q8_0": 21, "Q2_K": 6.0}
    best = fit.recommend(variants(laptop, 20e9, sizes), int(20e9))
    assert best is not None and best.quant == "Q4_K_M"


def test_never_recommends_a_version_that_is_too_big(laptop: HardwareInfo) -> None:
    assert fit.recommend(variants(laptop, 70e9, {"Q4_K_M": 42}), int(70e9)) is None


def test_guidance_agrees_with_verdicts(laptop: HardwareInfo) -> None:
    """The advice, the filter and the labels must never contradict each other."""
    guidance = fit.guidance(laptop)
    for params, expected, above in (
        (guidance["gpu_params"], fit.GPU, fit.PARTIAL),
        (guidance["max_params"], fit.PARTIAL, fit.TOO_BIG),
    ):
        size = int(params * fit.Q4_BYTES_PER_PARAM)
        assert fit.verdict(int(size * 0.99), laptop, int(params * 0.99)) == expected
        assert fit.verdict(int(size * 1.02), laptop, int(params * 1.02)) == above


def test_groups_split_files_and_skips_helpers() -> None:
    found = group_variants(
        [
            {"rfilename": "big-Q8_0-00002-of-00002.gguf", "size": 5},
            {"rfilename": "big-Q8_0-00001-of-00002.gguf", "size": 10},
            {"rfilename": "broken-Q6_K-00001-of-00002.gguf", "size": 1},
            {"rfilename": "small-Q4_K_M.gguf", "size": 7, "lfs": {"sha256": "abc"}},
            {"rfilename": "mmproj-F16.gguf", "size": 1},
            {"rfilename": "MTP/model-Q8_0.gguf", "size": 1},
            {"rfilename": "README.md", "size": 1},
        ]
    )
    assert [(v.quant, v.size, len(v.files)) for v in found] == [("Q4_K_M", 7, 1), ("Q8_0", 15, 2)]
    assert found[1].files[0]["path"].endswith("00001-of-00002.gguf")
