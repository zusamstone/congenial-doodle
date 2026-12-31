"""
The models on this PC.

The models folders are the only record: every .gguf file in them is a model. The layout,
author/repository/file.gguf, is the one LM Studio uses, so pointing the app at an
LM Studio models folder works.

A model's id is its path in its folder. The ids of the main folder have nothing in front,
those of a folder that the person added have a prefix made from that folder's path.
"""
import hashlib
import os
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Optional, Sequence, Tuple

import lm_studio
from hub import fit, gguf
from utils.hardware_detection import HardwareInfo
from utils.safe_paths import inside

_PART = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_PROJECTOR = re.compile("mmproj", re.IGNORECASE)
# The last ones turn text into numbers for searching, and can't answer.
_NOT_A_MODEL = re.compile(r"mmproj|imatrix|^mtp-|-draft|embed", re.IGNORECASE)
# A colon can't be in the name of a file on Windows, so no path looks like this.
_PREFIX = re.compile(rf"{lm_studio.PREFIX}|folder-[0-9a-f]{{8}}:/")


def prefix_for(folder: Path) -> str:
    """
    What the ids of the models in an added folder start with. It comes from the path, so
    a model keeps its settings when the folders change order, or one is added again. It
    doesn't show the path, because other apps get to see the ids.
    """
    path = os.path.normcase(folder).encode("utf-8", "surrogatepass")
    return f"folder-{hashlib.sha256(path).hexdigest()[:8]}:/"


def split_id(model_id: str) -> Tuple[str, str]:
    """The prefix of a model's id, and the path in its folder."""
    match = _PREFIX.match(model_id)
    return (match.group(), model_id[match.end():]) if match else ("", model_id)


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


def _helpers(path: Path, root: Optional[Path] = None) -> List[Path]:
    """The files beside a model that let it see or hear, whichever model they are for."""
    if root is None:
        folders = (path.parent, path.parent.parent)
    else:
        base = root.resolve()
        parent = path.resolve().parent
        up = parent.parent
        candidates: List[Path] = []
        if parent.is_relative_to(base):
            candidates.append(parent)
        if up.is_relative_to(base) and up not in (base, base / "added"):
            candidates.append(up)
        folders = tuple(candidates)
    return [
        file for folder in folders for file in sorted(folder.glob("*.gguf"))
        if _PROJECTOR.search(file.name)
    ]


def projector_of(path: Path, root: Optional[Path] = None) -> Optional[Path]:
    """
    The file that lets a model see pictures, if there is one. It is beside the model, or one
    folder up when a repository has a folder for each version. A file that is only for
    sound doesn't count, because the app has no sound to give a model.
    """
    for file in _helpers(path, root):
        if gguf.purpose_of_file(file) != gguf.HEARS:
            return file
    return None


def size_of(path: Path, pictures: bool = True, root: Optional[Path] = None) -> int:
    """The size of a model with all its parts. Raises OSError if one is missing."""
    projector = projector_of(path, root) if pictures else None
    files = [*_parts(path), *([projector] if projector else [])]
    return sum(file.stat().st_size for file in files)


def list_models(
    root: Path,
    hardware: HardwareInfo,
    context: int = fit.DEFAULT_CONTEXT,
    chosen: Optional[Dict[str, Tuple[Optional[int], Optional[int], bool, bool]]] = None,
    prefix: str = "",
    leave_out: Sequence[Path] = (),
) -> List[Dict[str, Any]]:
    """
    List every complete model in a folder. `chosen` has the context length, the graphics
    card layers, the cache and the use of pictures that the person set for a model. The ids
    start with `prefix`, and anything in the folders `leave_out` is skipped.
    """
    models = []
    for path in sorted(root.rglob("*.gguf")) if root.is_dir() else []:
        split = _PART.search(path.name)
        if _NOT_A_MODEL.search(path.name) or (split and split.group(1) != "00001"):
            continue
        if any(path.is_relative_to(other) for other in leave_out):
            continue
        try:
            size = size_of(path, True, root)
        except OSError:
            continue  # A part is missing, so the model can't load
        # Such as a model for searching or for making pictures, whatever its name is. A
        # file that doesn't say stays, and loading it tells.
        if gguf.purpose_of_file(path) not in (gguf.CHAT, None):
            continue
        model_id = prefix + path.relative_to(root).as_posix()
        own_context, gpu_layers, small, pictures = (chosen or {}).get(
            model_id, (None, None, False, True)
        )
        needed = size if pictures else size_of(path, False, root)
        found = estimate(
            path, needed, hardware, own_context or context, gpu_layers, small_cache=small
        )
        models.append(
            {
                "id": model_id,
                "path": str(path),
                "folder": str(root),
                "name": _PART.sub("", path.name).removesuffix(".gguf"),
                "quant": fit.quant_of(_PART.sub("", path.name)),
                "size": size,
                "params": fit.params_from_name(path.stem),
                "pictures": projector_of(path, root) is not None,
                "from_lm_studio": prefix == lm_studio.PREFIX,
                **found.to_dict(),
            }
        )
    return models


def resolve(root: Path, model_id: str) -> Optional[Path]:
    """Turn a model id into its file, or None if it isn't a model in the folder."""
    path = inside(root, model_id)
    return path if path and path.suffix.lower() == ".gguf" and path.is_file() else None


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


def delete_incomplete(root: Path, path: Path) -> None:
    """
    Tidy up where a download was given up: parts of a model that isn't complete, and
    folders that are empty. A complete model stays.
    """
    parts = _parts(path)
    if not all(part.is_file() for part in parts):
        for part in parts:
            part.unlink(missing_ok=True)
    _delete_unused_helpers(root, _helpers(path, root))
    _remove_empty(root, path.parent)


def _delete_unused_helpers(root: Path, helpers: List[Path]) -> None:
    """What lets a model see pictures is no use without a model."""
    for helper in helpers:
        if helper.is_relative_to(root.resolve()):
            others = helper.parent.rglob("*.gguf")
            if all(_NOT_A_MODEL.search(file.name) for file in others):
                helper.unlink(missing_ok=True)
                _remove_empty(root, helper.parent)


def _remove_empty(root: Path, start: Path) -> None:
    for folder in (start, *start.parents):
        if folder == root.resolve() or not folder.is_dir() or any(folder.iterdir()):
            break
        folder.rmdir()


def delete(root: Path, path: Path) -> None:
    """Delete a model's files, and the folders that leaves empty."""
    helpers = _helpers(path, root)
    for part in _parts(path):
        part.unlink(missing_ok=True)
    _delete_unused_helpers(root, helpers)
    _remove_empty(root, path.parent)
