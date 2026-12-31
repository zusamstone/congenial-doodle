from typing import Any

import pytest

from image_apps import _model_of
from image_prompts import DEFAULTS, STARTER_STYLES, Wording, guess, join, tidy, wording


@pytest.mark.parametrize(("name", "kind", "sure"), [
    ("ponyDiffusionV6XL.safetensors", "pony", True),
    ("cyberrealisticPony_v110.safetensors", "pony", True),
    ("ponyV7_base.safetensors", "sentences", True),
    ("waiIllustriousSDXL_v150.safetensors", "tags", True),
    ("animagine-xl-4.0-opt.safetensors", "tags", True),
    ("NoobAI-XL-v1.1.safetensors", "tags", True),
    ("anima-turbo.safetensors", "anima", True),
    ("animalMix.safetensors", "sdxl", False),
    ("flux-2-klein-4b-Q4_K_M.gguf", "sentences", True),
    ("z_image_turbo_bf16.safetensors", "sentences", True),
    ("qwen-image-Q4.gguf", "sentences", True),
    ("sd3.5_medium.safetensors", "sentences", True),
    ("v1-5-pruned-emaonly.safetensors [6ce0161689]", "phrases", True),
    ("sd_turbo.safetensors", "phrases", True),
    ("sd_xl_base_1.0.safetensors", "sdxl", True),
    ("myMerge_v31.safetensors", "sdxl", False),
    ("", "sdxl", False),
])
def test_knows_models_by_name(name: str, kind: str, sure: bool) -> None:
    found = guess(name, {})
    assert (found.kind, found.sure) == (kind, sure)


def test_the_file_knows_better_than_its_name() -> None:
    def kind(architecture: str, name: str = "myMerge", **more: str) -> tuple[str, bool]:
        about: dict[str, Any] = {"modelspec.architecture": architecture, **more}
        found = guess(name, about)
        return found.kind, found.sure

    assert kind("stable-diffusion-v1") == ("phrases", True)
    assert kind("flux-1-dev") == ("sentences", True)
    assert kind("stable-diffusion-3-5-large") == ("sentences", True)
    # SDXL inside can be anything, unless a name says so.
    assert kind("stable-diffusion-xl-v1-base") == ("sdxl", False)
    assert kind("stable-diffusion-xl-v1-base", "somePonyMix") == ("pony", True)
    merged = {"modelspec.merged_from": "Illustrious-XL-v1.0, other"}
    assert kind("stable-diffusion-xl-v1-base", **merged) == ("tags", True)


def test_reads_a_workflow() -> None:
    workflow = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "mystery.safetensors"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "q", "type": "flux2"}},
    }
    model, folder, encoder = _model_of(workflow)
    assert (model, folder) == ("mystery.safetensors", "diffusion_models")
    assert guess(model, {}, encoder).kind == "sentences"


def test_tidies_what_small_models_write() -> None:
    before = DEFAULTS["tags"].before
    assert tidy(
        "Tags: A girl, blue_hair, Blue Hair, masterpiece,\n- rain\n2. umbrella.", "tags", before
    ) == "1girl, blue hair, rain, umbrella"
    assert tidy("two women, a black cat", "tags", "") == "2girls, a black cat"
    assert tidy('"A fox.\nIt reads."', "sentences", "") == "A fox. It reads."
    assert len(tidy(", ".join(map(str, range(99))), "phrases", "").split(", ")) == 20


def test_joins_sentences_and_lists() -> None:
    assert join("best quality, ", "a fox", "", "watercolor") == "best quality, a fox, watercolor"
    assert join("", "A fox reads.", "An oil painting.") == "A fox reads. An oil painting."


def test_a_person_can_change_and_empty_a_wording() -> None:
    own = {"pony": Wording(before="")}
    changed = wording("pony", own)
    assert changed.before == "" and changed.instruction == DEFAULTS["pony"].instruction
    assert wording("tags", own) == DEFAULTS["tags"]


def test_a_style_suits_the_kind_of_model() -> None:
    style = STARTER_STYLES[0]
    assert style.for_kind("sentences") == style.sentence
    assert style.for_kind("pony") == style.words
    assert style.model_copy(update={"sentence": ""}).for_kind("sentences") == style.words
