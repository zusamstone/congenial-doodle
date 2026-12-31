import re
from typing import Any

import pytest

from image_prompts import guess
from image_recipes import _PIECES, FAMILIES, advice, differences, files_of


@pytest.mark.parametrize(("model", "family", "side", "steps", "guidance", "sampler"), [
    ("sd_xl_base_1.0.safetensors", "SDXL", 1024, 25, 7, "dpmpp_2m"),
    ("sd_xl_turbo_1.0_fp16.safetensors", "SDXL Turbo", 512, 4, 1, "euler_ancestral"),
    ("sdxl_lightning_8step.safetensors", "SDXL Lightning", 1024, 8, 1, "euler"),
    ("v1-5-pruned-emaonly.safetensors", "Stable Diffusion 1.5", 512, 20, 8, "euler"),
    ("sd_turbo.safetensors", "SD Turbo", 512, 4, 1, "euler"),
    ("ponyDiffusionV6XL.safetensors", "Pony Diffusion V6 XL", 1024, 25, 7, "euler_ancestral"),
    # Fast versions that others made, and models that nobody here knows.
    ("ponyRealism_v22Lightning.safetensors", None, 1024, 6, 1, "euler"),
    ("juggernautXL_hyper_8steps.safetensors", None, 1024, 8, 1, "euler"),
    ("v2-1_768-ema-pruned.safetensors", None, 512, 25, 6, "euler"),
    ("flux2_dev_fp8mixed.safetensors", None, 1024, 25, 4, "euler"),
    ("noobaiXLNAIXL_vPred10Version.safetensors", "NoobAI-XL V-Pred", 1024, 28, 5, "euler"),
    ("anima-base-v1.0.safetensors", "Anima", 1024, 30, 4.5, "er_sde"),
    ("flux-2-klein-4b.safetensors", "FLUX.2 klein 4B", 1024, 4, 1, "euler"),
    ("flux-2-klein-base-9b-fp8.safetensors", "FLUX.2 klein base 9B", 1024, 50, 4, "euler"),
    ("flux3-image-klein-int8.safetensors", "FLUX.3 klein", 1024, 15, 1, "er_sde"),
    ("z_image_turbo_bf16.safetensors", "Z-Image Turbo", 1024, 8, 1, "res_multistep"),
    ("qwen_image_2512_fp8.safetensors", "Qwen-Image", 1328, 50, 4, "euler"),
    ("qwen_image_edit_2511.safetensors", None, 1024, 25, 4, "euler"),
])
def test_what_suits_a_model(
    model: str, family: str | None, side: int, steps: int, guidance: float, sampler: str
) -> None:
    found = advice(model, guess(model, {}).kind)
    recipe = found.recipe
    assert found.family == family and bool(found.source) == bool(family)
    assert (recipe.width, recipe.height) == (side, side)
    assert (recipe.steps, recipe.guidance, recipe.sampler) == (steps, guidance, sampler)


def test_the_kind_that_the_person_chose_counts() -> None:
    assert advice("mystery.safetensors", "pony").family == "Pony Diffusion V6 XL"
    assert advice("mystery.safetensors", "sentences").family is None


def test_the_table_agrees_with_itself() -> None:
    for family in FAMILIES:
        assert family.steps[0] <= family.recipe.steps <= family.steps[1], family.name
        assert family.guidance[0] <= family.recipe.guidance <= family.guidance[1], family.name
        assert all(name in _PIECES for name in family.needs)
    for pattern, piece in _PIECES.values():
        others = [other for other, _ in _PIECES.values() if re.search(other, piece.file)]
        assert others == [pattern]


def test_points_out_what_is_unusual_in_a_workflow() -> None:
    def workflow(steps: int, cfg: float, side: int, **more: Any) -> dict[str, Any]:
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "z_image_turbo.safetensors"}},
            "2": {"class_type": "KSampler", "inputs": {"steps": steps, "cfg": cfg}},
            "3": {"class_type": "EmptySD3LatentImage", "inputs": {"width": side, "height": side}},
            **more,
        }

    def found(*numbers: Any, **more: Any) -> list[str]:
        return differences(workflow(*numbers, **more), "z_image_turbo.safetensors", "sentences")

    assert found(8, 1, 1024) == []
    steps, guidance, size = found(30, 5, 256)
    assert "30 steps" in steps and "guidance (cfg) is 5" in guidance and "256 × 256" in size
    lora = {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "Lightning-4steps"}}
    assert found(30, 5, 256, a=lora) == []
    # Two stages, or a number that comes from another node.
    second = {"class_type": "KSampler", "inputs": {"steps": 30, "cfg": ["9", 0]}}
    assert found(30, 1, 1024, a=second) == []
    gguf = {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "x.gguf"}}
    assert files_of({"a": gguf, "b": lora}) == [("loras", "Lightning-4steps")]
