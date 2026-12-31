"""
The models that the built-in image generator can use.

Most newer image models are several files that must match: one that draws, one that
understands the text and one that turns the result into a picture. Their names don't say
which belong together, so the app has a short list of sets that were tried with its engine.
Models that are one file with everything in it, such as SDXL and those made from it, can be
added by hand.

The files are in the folder "Image models" inside a models folder. The files on the disk are
the only record of what is there.
"""
import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Literal, Optional, Sequence, Set, Tuple

from hub import fit
from image_prompts import Kind
from utils.hardware_detection import HardwareInfo
from utils.safe_paths import inside

FOLDER = "Image models"
OWN_FOLDER = "added"  # Inside of it, only so that the person sees where theirs go
OWN = "own:"  # What the ids of files that the person added start with
DOWNLOAD = "image-model"  # In place of a repository, for the list of downloads

# draws: the image model itself. reads: understands the description. paints: makes the
# picture out of the result. whole: all of it in one file.
Role = Literal["draws", "reads", "paints", "whole"]
_OPTIONS: Dict[Role, str] = {
    "draws": "--diffusion-model", "reads": "--llm", "paints": "--vae", "whole": "--model",
}


@dataclass(frozen=True)
class File:
    role: Role
    repo_id: str
    revision: str  # The commit that the size and checksum are of
    path: str
    size: int
    sha256: str

    def place(self, folder: Path) -> Path:
        return folder / self.repo_id / self.path

    def to_download(self) -> Dict[str, Any]:
        return {
            "repo_id": self.repo_id, "revision": self.revision, "path": self.path,
            "size": self.size, "sha256": self.sha256,
        }


@dataclass(frozen=True)
class ImageModel:
    """A set of files that makes pictures, and the numbers its maker recommends."""

    id: str
    name: str
    about: str
    license: str
    page: str  # Where the maker describes it
    kind: Kind
    side: int
    steps: int
    guidance: float
    files: Tuple[File, ...]
    parts: Dict[str, int] = field(default_factory=dict)  # For one file: what is in it

    @property
    def size(self) -> int:
        return sum(file.size for file in self.files)

    def needs(self) -> fit.PictureNeeds:
        """The memory for each of the steps on the way to a picture."""
        sizes = {file.role: file.size for file in self.files}
        drawing = self.parts.get("draws") or sizes.get("draws") or sizes.get("whole", 0)
        return fit.PictureNeeds(
            reading=self.parts.get("reads") or sizes.get("reads", 0), drawing=drawing,
            side=self.side,
        )


_QWEN = File(
    "reads", "unsloth/Qwen3-4B-GGUF", "22c9fc8a8c7700b76a1789366280a6a5a1ad1120",
    "Qwen3-4B-Q4_K_M.gguf", 2497281312,
    "f6f851777709861056efcdad3af01da38b31223a3ba26e61a4f8bf3a2195813a",
)
_FLUX_VAE = File(
    "paints", "Comfy-Org/Flux-2-Klein-4B", "5b3abca5c0dc1ecd4eaf3340868d09063fc1c965",
    "split_files/vae/flux2-vae.safetensors", 336211292,
    "868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3",
)
_KLEIN = "leejet/FLUX.2-klein-4B-GGUF", "3b1f5a9dc3abb32238b053aeb3d823c30afdacbd"
_KLEIN_PAGE = "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B"

# The best one for most people first. Only licenses that also allow commercial use.
CATALOG: Tuple[ImageModel, ...] = (
    ImageModel(
        id="flux2-klein-4b-q4", name="FLUX.2 klein 4B",
        about="Fast, and follows a description closely. The best start for most PCs.",
        license="Apache 2.0", page=_KLEIN_PAGE,
        kind="sentences", side=1024, steps=4, guidance=1,
        files=(
            File("draws", *_KLEIN, "flux-2-klein-4b-Q4_0.gguf", 2460378560,
                 "d1023499ef3f2f82ff7c50e6778495195c1b6cc34835741778868428111f9ff4"),
            _QWEN, _FLUX_VAE,
        ),
    ),
    ImageModel(
        id="flux2-klein-4b-q8", name="FLUX.2 klein 4B, finer",
        about="The same model, stored more exactly. Small details come out a little better.",
        license="Apache 2.0", page=_KLEIN_PAGE,
        kind="sentences", side=1024, steps=4, guidance=1,
        files=(
            File("draws", *_KLEIN, "flux-2-klein-4b-Q8_0.gguf", 4300629440,
                 "0bba6951258ec8f92d51114a8fa13e66828297bfff58a738f52729b3ef66fa28"),
            _QWEN, _FLUX_VAE,
        ),
    ),
    ImageModel(
        id="z-image-turbo-q4", name="Z-Image Turbo",
        about="Strong at realistic photos and at writing words in a picture. Slower than klein.",
        license="Apache 2.0", page="https://huggingface.co/Tongyi-MAI/Z-Image-Turbo",
        kind="sentences", side=1024, steps=8, guidance=1,
        files=(
            File("draws", "leejet/Z-Image-Turbo-GGUF", "c61c0e422dc8b541b7548cf33a4ef8302b0f8085",
                 "z_image_turbo-Q4_K.gguf", 3864250304,
                 "14b375ab4f226bc5378f68f37e899ef3c2242b8541e61e2bc1aff40976086fbd"),
            _QWEN,
            File("paints", "Comfy-Org/Z-Image-Turbo", "6fc90a3b1b653e935a0d175e260736de25b84df5",
                 "split_files/vae/ae.safetensors", 335304388,
                 "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38"),
        ),
    ),
    ImageModel(
        id="sdxl-base", name="Stable Diffusion XL",
        about="Older, with a list of what to avoid. Takes many more steps.",
        license="CreativeML Open RAIL++-M",
        page="https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0",
        kind="sdxl", side=1024, steps=25, guidance=6,
        files=(
            File("whole", "stabilityai/stable-diffusion-xl-base-1.0",
                 "462165984030d82259a11f4367a4eed129e94a7b", "sd_xl_base_1.0.safetensors",
                 6938078334, "31e35c80fc4829d14f90153f4c74cd59c90b779f6afe05a74cd6120b893f7e5b"),
        ),
        parts={"draws": 5_135_000_000, "reads": 1_636_000_000},
    ),
    ImageModel(
        id="sd-1.5", name="Stable Diffusion 1.5",
        about="Small and old. For PCs with little memory, with simpler and smaller pictures.",
        license="CreativeML Open RAIL-M",
        page="https://huggingface.co/stable-diffusion-v1-5/stable-diffusion-v1-5",
        kind="phrases", side=512, steps=25, guidance=7,
        files=(
            File("whole", "Comfy-Org/stable-diffusion-1.5",
                 "9cfd069101959ca3828bf9c04a4419870832b74f",
                 "v1-5-pruned-emaonly-fp16.safetensors", 2132696762,
                 "e9476a13728cd75d8279f6ec8bad753a66a1957ca375a1464dc63b37db6e3916"),
        ),
        parts={"draws": 1_720_000_000, "reads": 246_000_000},
    ),
)


def find(model_id: str) -> Optional[ImageModel]:
    return next((model for model in CATALOG if model.id == model_id), None)


def folders(roots: Iterable[Path]) -> List[Path]:
    """Where image models can be, for these models folders."""
    return [root / FOLDER for root in roots]


def _found(file: File, places: Sequence[Path]) -> Optional[Path]:
    """Where a file is, if it is complete."""
    for place in places:
        path = file.place(place)
        try:
            if path.stat().st_size == file.size:
                return path
        except OSError:
            pass
    return None


def missing(model: ImageModel, places: Sequence[Path]) -> List[File]:
    """What still has to be downloaded. Models share files, so that can be a part of it."""
    return [file for file in model.files if _found(file, places) is None]


def _header(path: Path) -> Tuple[Set[str], Dict[str, Any]]:
    """The names of what is in a file, and what the file says about itself."""
    with path.open("rb") as handle:
        length = struct.unpack("<Q", handle.read(8))[0]
        if not 2 <= length <= 100_000_000:
            raise ValueError("Not a safetensors file")
        header = json.loads(handle.read(length))
    about = header.pop("__metadata__", None) or {}
    return set(header), about if isinstance(about, dict) else {}


def _is_whole(names: Set[str]) -> bool:
    """Whether a file has all three parts, as models for one file do."""
    def has(*starts: str) -> bool:
        return any(name.startswith(starts) for name in names)

    return (
        has("model.diffusion_model.") and has("first_stage_model.")
        and has("cond_stage_model.", "conditioner.", "text_encoders.")
    )


@dataclass(frozen=True)
class OwnModel:
    """A file that the person put in the folder."""

    id: str
    path: Path
    size: int
    about: Dict[str, Any]
    problem: Optional[str] = None

    @property
    def name(self) -> str:
        return self.path.stem

    def needs(self) -> fit.PictureNeeds:
        # Without looking deeper, all of it counts as the part that draws.
        return fit.PictureNeeds(reading=0, drawing=self.size, side=1024)


def own_models(places: Sequence[Path]) -> List[OwnModel]:
    """The files that the person added, whether they work or not."""
    found: Dict[str, OwnModel] = {}
    for place in places:
        folder = place / OWN_FOLDER
        for path in sorted(folder.rglob("*")) if folder.is_dir() else []:
            if path.suffix.lower() not in (".safetensors", ".gguf") or not path.is_file():
                continue
            model_id = OWN + path.relative_to(folder).as_posix()
            if model_id not in found:
                found[model_id] = _look_at(model_id, path)
    return list(found.values())


def _look_at(model_id: str, path: Path) -> OwnModel:
    problem, about = None, {}
    size = path.stat().st_size
    if path.suffix.lower() == ".gguf":
        problem = "Only .safetensors files that have everything in them can be added."
    else:
        try:
            names, about = _header(path)
            if not _is_whole(names):
                problem = (
                    "This is only one part of a model. Files that you add must have "
                    "everything in them, as those for SDXL usually do."
                )
        except (OSError, ValueError, struct.error, AttributeError, RecursionError):
            problem = "This file is damaged, or its download hasn't finished."
    return OwnModel(model_id, path, size, about, problem)


def find_own(model_id: str, places: Sequence[Path]) -> Optional[OwnModel]:
    """A file that the person added, by its id."""
    if not model_id.startswith(OWN):
        return None
    for place in places:
        path = inside(place / OWN_FOLDER, model_id.removeprefix(OWN))
        if path and path.suffix.lower() == ".safetensors" and path.is_file():
            return _look_at(model_id, path)
    return None


def options_for(model: ImageModel, places: Sequence[Path]) -> List[str]:
    """What tells the engine which files to use."""
    options: List[str] = []
    for file in model.files:
        options += [_OPTIONS[file.role], str(_found(file, places))]
    return options


def to_dict(model: ImageModel, places: Sequence[Path], hardware: HardwareInfo) -> Dict[str, Any]:
    """A model of the list for the interface, with how it would run on this PC."""
    left = missing(model, places)
    return {
        "id": model.id, "name": model.name, "about": model.about, "license": model.license,
        "page": model.page, "size": model.size, "to_download": sum(file.size for file in left),
        "downloaded": not left, "own": False, "problem": None,
        **fit.estimate_picture(model.needs(), hardware).to_dict(),
    }


def own_to_dict(model: OwnModel, hardware: HardwareInfo) -> Dict[str, Any]:
    return {
        "id": model.id, "name": model.name, "about": "Added by you", "license": None,
        "page": None, "size": model.size, "to_download": 0, "downloaded": True, "own": True,
        "problem": model.problem, **fit.estimate_picture(model.needs(), hardware).to_dict(),
    }


def recommend(models: Sequence[Dict[str, Any]]) -> Optional[str]:
    """The id of the model to suggest: the first of the list that suits this PC best."""
    for wanted in (fit.GPU, fit.PARTIAL, fit.CPU):
        for model in models:
            if model["fit"] == wanted and not model["own"]:
                return str(model["id"])
    return None


def delete(model: ImageModel, places: Sequence[Path], keep: Iterable[str] = ()) -> None:
    """
    Delete a model's files, except those that another complete model needs, or one whose
    name is in `keep`, because it is being downloaded.
    """
    needed = {
        file for other in CATALOG if other.id != model.id
        and (other.name in keep or not missing(other, places)) for file in other.files
    }
    for place in places:
        for file in model.files:
            if file not in needed:
                path = file.place(place)
                path.unlink(missing_ok=True)
                _remove_empty(place, path.parent)


def _remove_empty(root: Path, folder: Path) -> None:
    while folder != root and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent
