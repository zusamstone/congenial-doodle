"""
The models on this PC.

The models folder is the only record: every .gguf file in it is a model. The layout,
author/repository/file.gguf, is the one LM Studio uses, so pointing the app at an
LM Studio models folder works.
"""
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from hub import fit, gguf
from utils.hardware_detection import HardwareInfo

_PART = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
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


def estimate(path: Path, size: int, hardware: HardwareInfo, context: int) -> fit.Estimate:
    """Say how a downloaded model would run on this PC."""
    params = fit.params_from_name(path.stem)
    return fit.estimate(size, hardware, params, context, gguf.shape_of_file(path))


def size_of(path: Path) -> int:
    """The size of a model with all its parts. Raises OSError if one is missing."""
    return sum(part.stat().st_size for part in _parts(path))


def list_models(
    root: Path, hardware: HardwareInfo, context: int = fit.DEFAULT_CONTEXT
) -> List[Dict[str, Any]]:
    """List every complete model in the models folder."""
    models = []
    for path in sorted(root.rglob("*.gguf")) if root.is_dir() else []:
        split = _PART.search(path.name)
        if _NOT_A_MODEL.search(path.name) or (split and split.group(1) != "00001"):
            continue
        try:
            size = size_of(path)
        except OSError:
            continue  # A part is missing, so the model can't load
        models.append(
            {
                "id": path.relative_to(root).as_posix(),
                "name": _PART.sub("", path.name).removesuffix(".gguf"),
                "quant": fit.quant_of(_PART.sub("", path.name)),
                "size": size,
                "params": fit.params_from_name(path.stem),
                **estimate(path, size, hardware, context).to_dict(),
            }
        )
    return models


def resolve(root: Path, model_id: str) -> Optional[Path]:
    """Turn a model id into its file, or None if it isn't a model in the folder."""
    path = (root / model_id).resolve()
    if path.suffix.lower() != ".gguf" or not path.is_relative_to(root.resolve()):
        return None
    return path if path.is_file() else None


def delete(root: Path, path: Path) -> None:
    """Delete a model's files, and the folders that leaves empty."""
    for part in _parts(path):
        part.unlink(missing_ok=True)
    for folder in path.parents:
        if folder == root.resolve() or any(folder.iterdir()):
            break
        folder.rmdir()
