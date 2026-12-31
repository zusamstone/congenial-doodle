"""
Which settings suit an image model, and which files it needs next to its own.

The numbers are those that the makers publish, or those in ComfyUI's own example for the
model where the makers say nothing. `source` is the page they are from. Only common models
are here. For every other one the app uses usual values and says so. Samplers and schedulers
have ComfyUI's names. The web UIs have others for the same thing.
"""
import re
from typing import Any, Dict, Iterable, List, Literal, NamedTuple, Optional, Tuple

from pydantic import BaseModel, Field

from image_prompts import Kind

_HUB = "https://huggingface.co/"
_EXAMPLES = "https://github.com/Comfy-Org/workflow_templates/blob/main/templates/"


class Recipe(BaseModel):
    """The settings for a picture."""

    width: int = 1024
    height: int = 1024
    steps: int
    guidance: float
    sampler: str = "euler"
    scheduler: str = "simple"


class Numbers(BaseModel):
    """What the person chose for one model. What is None is the recommended value."""

    width: Optional[int] = Field(None, ge=256, le=4096, multiple_of=8)
    height: Optional[int] = Field(None, ge=256, le=4096, multiple_of=8)
    steps: Optional[int] = Field(None, ge=1, le=150)
    guidance: Optional[float] = Field(None, ge=0, le=30)
    sampler: Optional[str] = Field(None, max_length=100)
    scheduler: Optional[str] = Field(None, max_length=100)


class Piece(BaseModel):
    """A file that a model needs and doesn't bring along."""

    what: Literal["text encoder", "VAE"]
    file: str
    folder: str  # Inside ComfyUI's models folder
    url: str


def _piece(what: Literal["text encoder", "VAE"], path: str) -> Piece:
    repository, _, inside = path.partition(":")
    return Piece(
        what=what, file=path.rpartition("/")[2].rpartition(":")[2],
        folder="vae" if what == "VAE" else "text_encoders",
        url=f"{_HUB}{repository}/blob/main/{inside}",
    )


# Each with a pattern that also finds it in another precision or under a usual other name.
_PIECES: Dict[str, Tuple[str, Piece]] = {
    "clip-l": (r"clip[-_]?l(?![a-z])", _piece(
        "text encoder", "comfyanonymous/flux_text_encoders:clip_l.safetensors")),
    "t5": (r"(?<!m)t5[-_]?(v1[-_.]?1[-_])?xxl", _piece(
        "text encoder", "comfyanonymous/flux_text_encoders:t5xxl_fp16.safetensors")),
    "qwen3-4b": (r"qwen[-_]?3[-_]4b", _piece(
        "text encoder",
        "Comfy-Org/z_image_turbo:split_files/text_encoders/qwen_3_4b.safetensors")),
    "qwen3-8b": (r"qwen[-_]?3[-_]8b", _piece(
        "text encoder",
        "Comfy-Org/flux2-klein-9B:split_files/text_encoders/qwen_3_8b_fp8mixed.safetensors")),
    "qwen3-0.6b": (r"qwen[-_]?3[-_]0?\.?6b", _piece(
        "text encoder",
        "circlestone-labs/Anima:split_files/text_encoders/qwen_3_06b_base.safetensors")),
    "qwen2.5-vl": (r"qwen[-_]?2\.?5[-_]vl", _piece(
        "text encoder", "Comfy-Org/Qwen-Image_ComfyUI:split_files/text_encoders/"
        "qwen_2.5_vl_7b_fp8_scaled.safetensors")),
    "qwen3-vl-8b": (r"qwen[-_]?3[-_]?vl[-_]8b", _piece(
        "text encoder", "Comfy-Org/Qwen-Image-2.1:text_encoders/"
        "qwen3vl_8b_int8_convrot.safetensors")),
    "flux-vae": (r"(^|/)ae\.|flux[-_.]?1?[-_]?(ae|vae)", _piece(
        "VAE", "Comfy-Org/z_image_turbo:split_files/vae/ae.safetensors")),
    "flux2-vae": (r"flux[-_.]?2[-_]?(ae|vae)|full_encoder_small_decoder", _piece(
        "VAE", "Comfy-Org/flux2-dev:split_files/vae/flux2-vae.safetensors")),
    "qwen-vae": (r"qwen[-_]?image[-_]?vae", _piece(
        "VAE", "Comfy-Org/Qwen-Image_ComfyUI:split_files/vae/qwen_image_vae.safetensors")),
    "qwen2.1-vae": (r"qwen[-_]?image[-_]?2\.?1[-_]?vae", _piece(
        "VAE", "Comfy-Org/Qwen-Image-2.1:vae/qwen_image_2.1_vae_bf16.safetensors")),
}


class Family(NamedTuple):
    """Models that want the same."""

    name: str
    kind: Kind
    pattern: str  # In a file's name. Empty for the usual one of its kind
    recipe: Recipe
    source: str
    steps: Tuple[int, int]  # What else is fine, so that nobody is warned for nothing
    guidance: Tuple[float, float]
    by_maker: bool = True  # Otherwise it is from ComfyUI's example
    sides: Tuple[int, int] = (0, 0)  # Of a square, where the maker allows more than usual
    needs: Tuple[str, ...] = ()
    fast: bool = False


def _square(side: int, steps: int, guidance: float, sampler: str, scheduler: str) -> Recipe:
    return Recipe(
        width=side, height=side, steps=steps, guidance=guidance, sampler=sampler,
        scheduler=scheduler,
    )


def _klein(size: str, base: bool) -> Family:
    encoder = "qwen3-4b" if size == "4B" else "qwen3-8b"
    return Family(
        f"FLUX.2 klein {'base ' if base else ''}{size}", "sentences",
        r"^(?!.*flux[-_.]?3).*klein" + (r"[-_ ]base" if base else "")
        + ("" if size == "4B" else r".*9b"),
        _square(1024, 50, 4, "euler", "simple") if base
        else _square(1024, 4, 1, "euler", "simple"),
        "https://github.com/black-forest-labs/flux2/blob/main/src/flux2/util.py",
        (20, 50) if base else (4, 4), (3.5, 5) if base else (1, 1),
        needs=(encoder, "flux2-vae"), fast=not base,
    )


# The first one that matches counts, so what is special comes first.
FAMILIES: List[Family] = [
    # Sentences
    _klein("9B", True), _klein("4B", True), _klein("9B", False), _klein("4B", False),
    Family(
        "FLUX.3 klein", "sentences", r"flux[-_.]?3.*klein",
        _square(1024, 15, 1, "er_sde", "simple"),
        _EXAMPLES + "image_flux3_klein_distilled_t2i.json", (8, 30), (1, 1), by_maker=False,
        needs=("flux2-vae",),
    ),
    Family(
        "FLUX.1 schnell", "sentences", r"schnell", _square(1024, 4, 1, "euler", "simple"),
        "https://github.com/black-forest-labs/flux/blob/main/src/flux/cli.py", (1, 8), (1, 1),
        needs=("clip-l", "t5", "flux-vae"), fast=True,
    ),
    Family(
        "FLUX.1 dev", "sentences",
        r"flux[-_.]?1?[-_.]?(krea[-_.]?)?dev(?!.*(kontext|fill|canny|depth))",
        _square(1024, 20, 1, "euler", "simple"),
        _EXAMPLES + "flux_dev_full_text_to_image.json", (18, 50), (1, 1), by_maker=False,
        needs=("clip-l", "t5", "flux-vae"),
    ),
    # ComfyUI's example takes res_multistep. The maker takes Euler, which works in every app,
    # while the other gave noise in stable-diffusion.cpp.
    Family(
        "Z-Image Turbo", "sentences", r"z[-_ ]?image[-_ ]?turbo",
        _square(1024, 8, 1, "euler", "simple"),
        _HUB + "Tongyi-MAI/Z-Image-Turbo", (6, 12), (1, 1), sides=(512, 2048),
        needs=("qwen3-4b", "flux-vae"), fast=True,
    ),
    Family(
        "Z-Image", "sentences", r"z[-_ ]?image", _square(1024, 30, 4, "euler", "simple"),
        _HUB + "Tongyi-MAI/Z-Image", (25, 50), (3, 5), sides=(512, 2048),
        needs=("qwen3-4b", "flux-vae"),
    ),
    Family(
        "Qwen-Image 2.1", "sentences", r"qwen[-_ ]?image[-_ ]?2\.1(?!.*(turbo|vae))",
        _square(1024, 40, 1, "euler", "simple"),
        _HUB + "Qwen/Qwen-Image-2.1", (25, 50), (1, 5), sides=(1024, 2048),
        needs=("qwen3-vl-8b", "qwen2.1-vae"),
    ),
    Family(
        "Qwen-Image", "sentences", r"qwen[-_ ]?image(?!.*(edit|layered|2\.1))",
        _square(1328, 50, 4, "euler", "simple"),
        _HUB + "Qwen/Qwen-Image-2512", (20, 50), (2.5, 5), sides=(1024, 1664),
        needs=("qwen2.5-vl", "qwen-vae"),
    ),
    Family(
        "Stable Diffusion 3.5 Large Turbo", "sentences", r"sd[-_ ]?3\.?5.*turbo",
        _square(1024, 4, 1, "euler", "simple"),
        "https://github.com/Stability-AI/sd3.5/blob/main/sd3_infer.py", (4, 8), (1, 1.5),
        fast=True,
    ),
    Family(
        "Stable Diffusion 3.5 Medium", "sentences", r"sd[-_ ]?3\.?5.*medium",
        _square(1024, 50, 5, "dpmpp_2m", "sgm_uniform"),
        "https://github.com/Stability-AI/sd3.5/blob/main/sd3_infer.py", (20, 60), (3.5, 6),
    ),
    Family(
        "Stable Diffusion 3.5 Large", "sentences", r"sd[-_ ]?3\.?5",
        _square(1024, 40, 4.5, "dpmpp_2m", "sgm_uniform"),
        "https://github.com/Stability-AI/sd3.5/blob/main/sd3_infer.py", (20, 60), (3.5, 6),
    ),
    Family(
        "Chroma1-HD", "sentences", r"chroma1?[-_ ]?hd", _square(1024, 40, 3, "euler", "beta"),
        _HUB + "lodestones/Chroma1-HD", (24, 50), (2.5, 5), needs=("t5", "flux-vae"),
    ),
    # A sentence and tags
    Family(
        "SDXL Turbo", "sdxl", r"sd[-_]?xl[-_ ]?turbo",
        _square(512, 4, 1, "euler_ancestral", "sgm_uniform"),
        _HUB + "stabilityai/sdxl-turbo", (1, 4), (0, 1), fast=True,
    ),
    Family(
        "SDXL Lightning", "sdxl", r"sd[-_]?xl[-_ ]?lightning",
        _square(1024, 4, 1, "euler", "sgm_uniform"),
        _HUB + "ByteDance/SDXL-Lightning", (2, 8), (0, 1), fast=True,
    ),
    Family(
        "SDXL", "sdxl", "", _square(1024, 25, 7, "dpmpp_2m", "karras"),
        _EXAMPLES + "image_sdxl_simple.json", (18, 60), (3, 9), by_maker=False,
    ),
    # Short phrases
    Family(
        "SD Turbo", "phrases", r"sd[-_ ]?turbo", _square(512, 4, 1, "euler", "sgm_uniform"),
        _HUB + "stabilityai/sd-turbo", (1, 4), (0, 1), fast=True,
    ),
    Family(
        "Stable Diffusion 1.5", "phrases",
        r"(?<![a-z0-9])(v?1[-._]?[45]|sd[-_ ]?1[-._]?5)(?![0-9])",
        _square(512, 20, 8, "euler", "normal"),
        "https://github.com/comfyanonymous/ComfyUI/blob/master/script_examples/"
        "basic_api_example.py", (18, 60), (4, 12), by_maker=False,
    ),
    # Tags
    Family(
        "Animagine XL 4", "tags", r"animagine", _square(1024, 28, 5, "euler_ancestral", "normal"),
        _HUB + "cagliostrolab/animagine-xl-4.0", (25, 28), (4, 7),
    ),
    Family(
        "NoobAI-XL V-Pred", "tags", r"noob.*v[-_ ]?pred", _square(1024, 28, 5, "euler", "normal"),
        _HUB + "Laxhar/noobai-XL-Vpred-1.0", (28, 35), (4, 5),
    ),
    Family(
        "NoobAI-XL", "tags", r"noob", _square(1024, 28, 5.5, "euler_ancestral", "normal"),
        _HUB + "Laxhar/noobai-XL-1.0", (25, 30), (5, 6),
    ),
    Family(
        "Illustrious XL", "tags", "", _square(1024, 28, 6, "euler_ancestral", "normal"),
        _HUB + "OnomaAIResearch/Illustrious-xl-early-release-v0", (20, 28), (5, 7.5),
    ),
    # Pony also wants "clip skip 2", which all these apps do by themselves for SDXL models.
    Family(
        "Pony Diffusion V6 XL", "pony", "", _square(1024, 25, 7, "euler_ancestral", "normal"),
        _HUB + "LyliaEngine/Pony_Diffusion_V6_XL", (20, 40), (4, 9),
    ),
    Family(
        "Anima Turbo", "anima", r"turbo", _square(1024, 10, 1, "euler", "simple"),
        _HUB + "circlestone-labs/Anima", (8, 12), (1, 1), sides=(512, 1536),
        needs=("qwen3-0.6b", "qwen-vae"), fast=True,
    ),
    Family(
        "Anima", "anima", "", _square(1024, 30, 4.5, "er_sde", "simple"),
        _HUB + "circlestone-labs/Anima", (30, 50), (4, 5), sides=(512, 1536),
        needs=("qwen3-0.6b", "qwen-vae"),
    ),
]

_FAST = re.compile(
    r"turbo|lightning|hyper|lcm|schnell|distill|dmd|(?<![0-9])\d{1,2}[-_ ]?steps?(?![a-z])",
    re.IGNORECASE,
)
_STEPS = re.compile(r"(?<![0-9])(\d{1,2})[-_ ]?steps?(?![a-z])", re.IGNORECASE)


class Advice(BaseModel):
    """What suits a model."""

    family: Optional[str] = None  # None if the app only has usual values for it
    source: Optional[str] = None
    by_maker: bool = False
    recipe: Recipe
    needs: List[Piece] = []


def family_of(model: str, kind: Kind) -> Optional[Family]:
    """The first one of this kind that the name fits. The kind counts, not just the name."""
    for family in FAMILIES:
        if family.kind == kind and re.search(family.pattern, model, re.IGNORECASE):
            # A fast version that someone made of a usual model wants something else.
            return family if family.fast or not _FAST.search(model) else None
    return None


def advice(model: str, kind: Kind) -> Advice:
    """The settings for a model with this name, which reads this kind of description."""
    found = _STEPS.search(model)
    named = min(max(int(found[1]), 1), 50) if found else None
    if family := family_of(model, kind):
        # Fast models are made for one number of steps, and often have it in their name.
        steps = named if named and family.fast else family.recipe.steps
        return Advice(
            family=family.name, source=family.source, by_maker=family.by_maker,
            recipe=family.recipe.model_copy(update={"steps": steps}),
            needs=[_PIECES[name][1] for name in family.needs],
        )
    side = 512 if kind == "phrases" else 1024
    if _FAST.search(model):
        return Advice(recipe=_square(side, named or 6, 1, "euler", "sgm_uniform"))
    if kind == "sentences":
        return Advice(recipe=_square(side, 25, 4, "euler", "simple"))
    return Advice(recipe=_square(side, 25, 6, "euler", "normal"))


def missing(needs: Iterable[Piece], there: Dict[str, List[str]]) -> List[Piece]:
    """Those that aren't among the files in these folders, also not in another version."""
    patterns = {piece.file: pattern for pattern, piece in _PIECES.values()}
    return [
        piece for piece in needs
        if not any(
            re.search(patterns[piece.file], name.replace("\\", "/"), re.IGNORECASE)
            for name in there.get(piece.folder, [])
        )
    ]


# A person's own workflow of ComfyUI

_FILES = {
    "ckpt_name": "checkpoints", "unet_name": "diffusion_models", "clip_name": "text_encoders",
    "clip_name1": "text_encoders", "clip_name2": "text_encoders",
    "clip_name3": "text_encoders", "clip_name4": "text_encoders", "vae_name": "vae",
    "lora_name": "loras",
}
# Others, such as those for GGUF files, look in lists of their own.
_LOADERS = {
    "CheckpointLoaderSimple", "UNETLoader", "CLIPLoader", "DualCLIPLoader", "TripleCLIPLoader",
    "QuadrupleCLIPLoader", "VAELoader", "LoraLoader", "LoraLoaderModelOnly",
}
_BUILT_IN = re.compile(r"^(pixel_space|tae[a-z0-9]+)$")


def files_of(workflow: Dict[str, Any]) -> List[Tuple[str, str]]:
    """The folder and name of every file that a workflow loads."""
    return [
        (_FILES[field], value)
        for node in workflow.values() if node.get("class_type") in _LOADERS
        for field, value in node.get("inputs", {}).items()
        if field in _FILES and isinstance(value, str) and not _BUILT_IN.match(value)
    ]


def _numbers(workflow: Dict[str, Any], *names: str) -> List[float]:
    return [
        value for node in workflow.values() for name, value in node.get("inputs", {}).items()
        if name in names and isinstance(value, (int, float)) and not isinstance(value, bool)
    ]


def _short(low: float, high: float) -> str:
    return f"{low:g}" if low == high else f"{low:g} to {high:g}"


def differences(workflow: Dict[str, Any], model: str, kind: Kind) -> List[str]:
    """Where a workflow is far from what suits its model. It is used as it is anyway."""
    family = family_of(model, kind)
    if family is None or any(
        folder == "loras" and _FAST.search(name) for folder, name in files_of(workflow)
    ):
        return []  # With such an addition, the model needs other numbers
    found = []
    steps, guidance = _numbers(workflow, "steps"), _numbers(workflow, "cfg")
    allowed = family.steps
    if (named := _STEPS.search(model)) and family.fast:
        allowed = (int(named[1]), int(named[1]))
    # More than one means several stages, which nobody can judge from here.
    if len(steps) == 1 and not allowed[0] <= steps[0] <= allowed[1]:
        found.append(f"It takes {steps[0]:g} steps. {family.name} is made for {_short(*allowed)}.")
    if len(guidance) == 1 and not family.guidance[0] <= guidance[0] <= family.guidance[1]:
        found.append(
            f"Its guidance (cfg) is {guidance[0]:g}. For {family.name}, "
            f"{_short(*family.guidance)} is recommended."
        )
    sizes = [
        (node["inputs"].get("width"), node["inputs"].get("height"))
        for node in workflow.values()
        if re.match(r"Empty.*Latent", str(node.get("class_type"))) and "inputs" in node
    ]
    if len(sizes) == 1 and all(isinstance(side, int) for side in sizes[0]):
        width, height = sizes[0]
        side = family.recipe.width
        low, high = family.sides if family.sides[1] else (side * 0.7, side * 1.45)
        if not low**2 <= width * height * 1.01 <= high**2 * 1.05:
            found.append(
                f"Its pictures are {width} × {height}. {family.name} is made for about "
                f"{side} × {side}."
            )
    return found
