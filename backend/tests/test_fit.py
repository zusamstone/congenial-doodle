from dataclasses import replace

import pytest

from hub import fit
from hub.client import _params, group_variants
from hub.gguf import Shape
from utils.hardware_detection import GPUInfo, HardwareInfo


def variants(hardware: HardwareInfo, params: float, sizes: dict[str, float]) -> list[fit.Variant]:
    return [
        fit.Variant(q, q, int(gb * 1e9), [], fit.estimate(int(gb * 1e9), hardware, int(params)))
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


def verdict(size: float, hardware: HardwareInfo, params: float) -> str:
    return fit.estimate(int(size), hardware, int(params)).fit


def test_verdicts(laptop: HardwareInfo) -> None:
    assert verdict(4.9e9, laptop, 8e9) == fit.GPU
    assert verdict(12e9, laptop, 20e9) == fit.PARTIAL
    assert verdict(40e9, laptop, 70e9) == fit.TOO_BIG
    assert verdict(4.9e9, replace(laptop, gpus=[]), 8e9) == fit.CPU
    assert fit.estimate(None, laptop).fit == fit.UNKNOWN


def test_counts_graphics_memory_that_other_apps_use(laptop: HardwareInfo) -> None:
    busy = replace(laptop, gpus=[replace(laptop.gpus[0], vram_free=5 * fit.GIB)])
    assert verdict(4.9e9, busy, 8e9) == fit.PARTIAL


def test_ignores_the_built_in_graphics_next_to_an_nvidia_card(laptop: HardwareInfo) -> None:
    both = replace(laptop, gpus=[GPUInfo("Intel Iris", "Intel", 32 * fit.GIB), *laptop.gpus])
    assert fit.gpu_budget(both) == fit.gpu_budget(laptop) == 7 * fit.GIB


# Qwen2.5 32B at Q4_K_M: 64 layers of 8 cache heads with 128 numbers each, twice.
QWEN_32B = Shape(layers=64, trained_context=32768, full_cells=64 * 8 * 256)


@pytest.mark.parametrize(
    ("vram", "ram", "expected", "layers"),
    [(8, 16, fit.TOO_BIG, 19), (8, 32, fit.PARTIAL, 19), (12, 32, fit.PARTIAL, 32)],
)
def test_splits_a_model_between_graphics_and_system_memory(
    laptop: HardwareInfo, vram: int, ram: int, expected: str, layers: int
) -> None:
    pc = replace(
        laptop, ram_total=ram * fit.GIB, gpus=[GPUInfo("RTX", "NVIDIA", vram * fit.GIB)]
    )
    found = fit.estimate(int(18.49 * fit.GIB), pc, shape=QWEN_32B)
    assert found.fit == expected
    assert round(found.gpu_share * 64) == layers
    assert found.gpu_memory <= fit.gpu_budget(pc)


def test_a_split_chosen_by_hand(laptop: HardwareInfo) -> None:
    pc = replace(laptop, ram_total=64 * fit.GIB)
    size = int(18.49 * fit.GIB)
    few = fit.estimate(size, pc, shape=QWEN_32B, gpu_layers=8)
    assert (few.fit, few.gpu_share, few.over_gpu) == (fit.PARTIAL, 0.125, False)
    assert fit.estimate(size, pc, shape=QWEN_32B, gpu_layers=0).fit == fit.CPU
    # One more than what fits is already too much, and so is everything.
    assert fit.estimate(size, pc, shape=QWEN_32B, gpu_layers=19).over_gpu is False
    assert fit.estimate(size, pc, shape=QWEN_32B, gpu_layers=20).over_gpu is True
    every = fit.estimate(size, pc, shape=QWEN_32B, gpu_layers=64)
    assert every.fit == fit.TOO_BIG and every.ram_memory == 0


def test_ram_decides_what_can_be_split(laptop: HardwareInfo) -> None:
    more_memory = replace(laptop, ram_total=64 * fit.GIB)
    assert verdict(30e9, laptop, 49e9) == fit.TOO_BIG
    assert verdict(30e9, more_memory, 49e9) == fit.PARTIAL


def test_recommends_the_best_version_that_fits_the_graphics_card(laptop: HardwareInfo) -> None:
    sizes = {"Q2_K": 3.2, "Q4_K_M": 4.9, "Q5_K_M": 5.7, "Q8_0": 8.5, "F16": 16}
    best = fit.recommend(variants(laptop, 8e9, sizes))
    assert best is not None and best.quant == "Q5_K_M"


def test_recommends_q4_when_nothing_fits_the_graphics_card(laptop: HardwareInfo) -> None:
    sizes = {"Q3_K_M": 9.6, "Q4_K_S": 11.4, "Q4_K_M": 12.0, "Q8_0": 13, "Q2_K": 6.0}
    best = fit.recommend(variants(laptop, 20e9, sizes))
    assert best is not None and best.quant == "Q4_K_M"


def test_never_recommends_too_big_or_too_compressed(laptop: HardwareInfo) -> None:
    assert fit.recommend(variants(laptop, 70e9, {"Q4_K_M": 42})) is None
    assert fit.recommend(variants(laptop, 40e9, {"Q2_K": 15, "Q4_K_M": 24})) is None


def test_guidance_agrees_with_verdicts(laptop: HardwareInfo) -> None:
    """The advice, the filter and the labels must never contradict each other."""
    guidance = fit.guidance(laptop)
    for params, expected, above in (
        (guidance["gpu_params"], fit.GPU, fit.PARTIAL),
        (guidance["max_params"], fit.PARTIAL, fit.TOO_BIG),
    ):
        size = params * fit.Q4_BYTES_PER_PARAM
        assert verdict(size * 0.99, laptop, params * 0.99) == expected
        assert verdict(size * 1.02, laptop, params * 1.02) == above


def test_the_name_wins_when_the_hub_counts_helper_files() -> None:
    raw = {"id": "unsloth/Qwen4-35B-A3B-GGUF", "gguf": {"total": 56.4e9}}
    assert _params(raw) == 35e9
    assert _params({"id": "a/Mixtral-8x7B", "gguf": {"total": 46.7e9}}) == 46.7e9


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


# Qwen4 35B, read from unsloth/Qwen4-35B-A3B-GGUF: 41 layers of 256 experts, and a lookup
# table of 160 million rows that fills a 10.73 GiB file of its own.
QWEN4 = Shape(
    layers=41, trained_context=1048576, full_cells=10240,
    expert_params=41 * 256 * 3 * 2048 * 512, table_params=128 * 160003086,
)
QWEN4_Q4 = int((22.04 + 10.73) * fit.GIB)
QWEN4_IQ3 = int((16.11 + 10.73) * fit.GIB)


def pc(vram: int, ram: int) -> HardwareInfo:
    card = GPUInfo("RTX", "NVIDIA", vram * fit.GIB)
    return HardwareInfo("Windows", "x64", "CPU", 8, 16, ram * fit.GIB, ram * fit.GIB, gpus=[card])


@pytest.mark.parametrize(
    ("vram", "ram", "size", "expected", "shared"),
    [
        (8, 16, QWEN4_IQ3, fit.PARTIAL, True),  # The 3-bit file on a small laptop
        (8, 16, QWEN4_Q4, fit.TOO_BIG, True),
        (8, 32, QWEN4_Q4, fit.PARTIAL, True),
        (16, 32, QWEN4_Q4, fit.PARTIAL, True),
        (24, 32, QWEN4_Q4, fit.GPU, False),  # 22 GiB of weights: the table isn't loaded
    ],
)
def test_a_model_of_experts_keeps_only_experts_in_system_memory(
    vram: int, ram: int, size: int, expected: str, shared: bool
) -> None:
    found = fit.estimate(size, pc(vram, ram), int(35e9), shape=QWEN4)
    assert (found.fit, found.experts_in_ram) == (expected, shared)
    assert found.gpu_memory <= fit.gpu_budget(pc(vram, ram))


def test_the_same_size_without_experts_is_split_through_its_layers() -> None:
    dense = replace(QWEN4, expert_params=0, table_params=0)
    found = fit.estimate(QWEN4_IQ3, pc(8, 16), int(35e9), shape=dense)
    assert (found.fit, found.experts_in_ram) == (fit.TOO_BIG, False)


def test_more_graphics_memory_takes_more_experts() -> None:
    small = fit.estimate(QWEN4_Q4, pc(8, 32), int(35e9), shape=QWEN4)
    large = fit.estimate(QWEN4_Q4, pc(16, 32), int(35e9), shape=QWEN4)
    assert small.ram_memory > large.ram_memory > 0
    assert small.gpu_share < large.gpu_share < 1


def test_layers_chosen_by_hand_split_a_model_of_experts_like_any_other() -> None:
    # llama.cpp only moves experts by itself when the number of layers is left to it.
    found = fit.estimate(QWEN4_Q4, pc(8, 32), int(35e9), shape=QWEN4, gpu_layers=10)
    assert not found.experts_in_ram
    assert found.gpu_share == pytest.approx(10 / 41, abs=0.001)


def test_only_a_big_lookup_table_stays_on_the_disk() -> None:
    assert fit.table_on_disk(QWEN4_Q4, QWEN4) == pytest.approx(10.73 * fit.GIB, rel=0.01)
    small = replace(QWEN4, table_params=128 * 1_000_000)
    assert fit.table_on_disk(QWEN4_Q4, small) == 0
    assert fit.table_on_disk(QWEN4_Q4, None) == 0


def test_experts_are_most_of_such_a_model() -> None:
    # Measured in the Q4_K_M file: 87.5% of 22.04 GiB.
    experts = fit.expert_memory(QWEN4_Q4, int(35.9e9), QWEN4)
    assert experts == pytest.approx(0.875 * 22.04 * fit.GIB, rel=0.03)
    # Without a parameter count it is a guess from the file's size, and never everything.
    assert 0 < fit.expert_memory(QWEN4_Q4, None, QWEN4) <= 0.95 * 22.1 * fit.GIB


@pytest.mark.parametrize(
    ("name", "expected"),
    [("unsloth/Qwen4-35B-A3B-GGUF", True), ("a/gemma-4-26B-A4B-it-GGUF", True),
     ("a/Qwen3-30B-A3B", True), ("a/Qwen3-8B-GGUF", False), ("a/Llama-3B-Alpha", False)],
)
def test_reads_from_a_name_that_a_model_has_experts(name: str, expected: bool) -> None:
    assert fit.named_with_experts(name) is expected


def test_a_search_and_the_model_page_agree_about_a_model_of_experts() -> None:
    # A search only has the name and a typical size. The page has the real file's shape.
    typical = int(35e9 * fit.Q4_BYTES_PER_PARAM)
    guessed = fit.estimate(typical, pc(8, 32), int(35e9), has_experts=True)
    exact = fit.estimate(QWEN4_Q4, pc(8, 32), int(35e9), shape=QWEN4)
    assert (guessed.fit, guessed.experts_in_ram) == (exact.fit, exact.experts_in_ram)
    assert guessed.ram_memory == pytest.approx(exact.ram_memory, rel=0.1)
    assert not fit.estimate(typical, pc(8, 32), int(35e9)).experts_in_ram
