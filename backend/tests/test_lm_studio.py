"""Finding LM Studio's models folder, which the person can have moved."""
import json
from pathlib import Path

import pytest

import lm_studio


def _made(folder: Path) -> Path:
    folder.mkdir(parents=True)
    return folder


def test_finds_nothing_without_lm_studio(tmp_path: Path) -> None:
    assert lm_studio.models_folder(tmp_path) is None


@pytest.mark.parametrize("home", [".lmstudio", ".cache/lm-studio"])
def test_finds_the_usual_folders(tmp_path: Path, home: str) -> None:
    models = _made(tmp_path / home / "models")
    assert lm_studio.models_folder(tmp_path) == models


def test_follows_a_moved_home_and_a_moved_models_folder(tmp_path: Path) -> None:
    _made(tmp_path / ".lmstudio" / "models")
    home = _made(tmp_path / "elsewhere")
    (tmp_path / ".lmstudio-home-pointer").write_text(f"{home}\n")
    assert lm_studio.models_folder(tmp_path) is None
    models = _made(home / "models")
    assert lm_studio.models_folder(tmp_path) == models
    big = _made(tmp_path / "big drive")
    settings = home / "settings.json"
    settings.write_text(json.dumps({"downloadsFolder": str(big)}))
    assert lm_studio.models_folder(tmp_path) == big
    settings.write_text(json.dumps({"downloadsFolder": "~/big drive"}))
    assert lm_studio.models_folder(tmp_path) == big
    settings.write_text(json.dumps({"downloadsFolder": str(tmp_path / "unplugged")}))
    assert lm_studio.models_folder(tmp_path) is None


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"downloadsFolder": 5}'])
def test_a_strange_settings_file_means_the_usual_folder(tmp_path: Path, text: str) -> None:
    models = _made(tmp_path / ".lmstudio" / "models")
    (tmp_path / ".lmstudio" / "settings.json").write_text(text)
    assert lm_studio.models_folder(tmp_path) == models
