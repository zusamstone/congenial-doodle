"""
The models on this PC.

The models folder is the only record: every .gguf file in it is a model. The layout,
author/repository/file.gguf, is the one LM Studio uses, so pointing the app at an
LM Studio models folder works.
"""
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Optional, Tuple

from hub import fit, gguf
from utils.hardware_detection import HardwareInfo

_PART = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_NOT_A_MODEL = re.compile(r"mmproj|imatrix|^mtp-|-draft", re.IGNORECASE)


def _parts(path: Path) -> List[Path]:
    """All files of a model, given its first one."""
    match = _PART.search(path.name)
    if not match:
        return [path]
    prefix = path.name[: match.start()]
    return [
        path.with_name(f"{prefix}-{number:05d}-of-{match.group(2)}.gguf")
        for number in range(1, int(match.group(2)) + 1)
    ]


def estimate(
    path: Path,
    size: int,
    hardware: HardwareInfo,
    context: int,
    gpu_layers: Optional[int] = None,
    shape: Optional[gguf.Shape] = None,
    small_cache: bool = False,
) -> fit.Estimate:
    """Say how a downloaded model would run on this PC."""
    params = fit.params_from_name(path.stem)
    shape = shape or gguf.shape_of_file(path)
    return fit.estimate(size, hardware, params, context, shape, gpu_layers, small_cache)


def projector_of(path: Path) -> Optional[Path]:
    """The file beside a model that lets it see pictures, if there is one."""
    return next(iter(sorted(path.parent.glob("*mmproj*.gguf"))), None)


def size_of(path: Path, pictures: bool = True) -> int:
    """The size of a model with all its parts. Raises OSError if one is missing."""
    projector = projector_of(path) if pictures else None
    files = [*_parts(path), *([projector] if projector else [])]
    return sum(file.stat().st_size for file in files)


def list_models(
    root: Path,
    hardware: HardwareInfo,
    context: int = fit.DEFAULT_CONTEXT,
    chosen: Optional[Dict[str, Tuple[Optional[int], Optional[int], bool, bool]]] = None,
) -> List[Dict[str, Any]]:
    """
    List every complete model in the models folder. `chosen` has the context length, the
    graphics card layers, the cache and the use of pictures that the person set for a model.
    """
    models = []
    for path in sorted(root.rglob("*.gguf")) if root.is_dir() else []:
        split = _PART.search(path.name)
        if _NOT_A_MODEL.search(path.name) or (split and split.group(1) != "00001"):
            continue
        try:
            size = size_of(path)
        except OSError:
            continue  # A part is missing, so the model can't load
        model_id = path.relative_to(root).as_posix()
        own_context, gpu_layers, small, pictures = (chosen or {}).get(
            model_id, (None, None, False, True)
        )
        needed = size if pictures else size_of(path, pictures=False)
        found = estimate(
            path, needed, hardware, own_context or context, gpu_layers, small_cache=small
        )
        models.append(
            {
                "id": model_id,
                "name": _PART.sub("", path.name).removesuffix(".gguf"),
                "quant": fit.quant_of(_PART.sub("", path.name)),
                "size": size,
                "params": fit.params_from_name(path.stem),
                "pictures": projector_of(path) is not None,
                **found.to_dict(),
            }
        )
    return models


def resolve(root: Path, model_id: str) -> Optional[Path]:
    """Turn a model id into its file, or None if it isn't a model in the folder."""
    path = (root / model_id).resolve()
    if path.suffix.lower() != ".gguf" or not path.is_relative_to(root.resolve()):
        return None
    return path if path.is_file() else None


def place_for(root: Path, name: str, model: str) -> Path:
    """
    Where to put a file that the person adds. `model` is the name of the model it is part
    of, because the parts of one model share a folder. Raises ValueError for a bad name.
    """
    folder = _PART.sub("", PureWindowsPath(model).name).removesuffix(".gguf")
    name = PureWindowsPath(name).name
    if not name.lower().endswith(".gguf") or _FORBIDDEN.search(name + folder):
        raise ValueError("Only .gguf files can be added.")
    if not folder.strip(". "):
        raise ValueError("This file needs a name.")
    return root / "added" / folder.strip(". ") / name


def delete(root: Path, path: Path) -> None:
    """Delete a model's files, and the folders that leaves empty."""
    for part in _parts(path):
        part.unlink(missing_ok=True)
    # What lets the model see pictures is no use without a model.
    helpers = [file for file in path.parent.glob("*.gguf") if "mmproj" in file.name.lower()]
    if len(helpers) == len(list(path.parent.glob("*.gguf"))):
        for helper in helpers:
            helper.unlink(missing_ok=True)
    for folder in path.parents:
        if folder == root.resolve() or any(folder.iterdir()):
            break
        folder.rmdir()
