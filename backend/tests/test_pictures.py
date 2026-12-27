from pathlib import Path

import pytest

import library
from hub.client import _abilities, find_projector
from utils.hardware_detection import HardwareInfo


def test_downloads_the_usual_picture_file() -> None:
    names = ["mmproj-F32.gguf", "mmproj-model-f16.gguf", "mmproj-Q8_0.gguf", "model-F16.gguf"]
    siblings = [{"rfilename": name, "size": 10} for name in names]
    found = find_projector(siblings)
    assert found is not None and found["path"] == "mmproj-model-f16.gguf"
    assert find_projector(siblings[3:]) is None


def test_a_picture_file_belongs_to_the_models_beside_it(
    tmp_path: Path, laptop: HardwareInfo
) -> None:
    folder = tmp_path / "acme" / "seer"
    folder.mkdir(parents=True)
    for name, size in (("a-Q4_K_M.gguf", 100), ("b-Q8_0.gguf", 200), ("mmproj-F16.gguf", 7)):
        (folder / name).write_bytes(b"x" * size)
    models = library.list_models(tmp_path, laptop)
    assert [(m["size"], m["pictures"]) for m in models] == [(107, True), (207, True)]
    assert library.size_of(folder / "a-Q4_K_M.gguf", pictures=False) == 100
    library.delete(tmp_path, folder / "a-Q4_K_M.gguf")
    assert (folder / "mmproj-F16.gguf").exists()
    library.delete(tmp_path, folder / "b-Q8_0.gguf")
    assert not folder.exists()


@pytest.mark.parametrize("name", ["a.exe", "..", 'a".gguf', ".gguf"])
def test_refuses_bad_names(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="gguf|name"):
        library.place_for(tmp_path, name, name)


def test_added_files_stay_in_the_models_folder(tmp_path: Path) -> None:
    added = library.place_for(tmp_path, "..\\..\\a-00002-of-00002.gguf", "a-00001-of-00002.gguf")
    assert added == tmp_path / "added" / "a" / "a-00002-of-00002.gguf"


def test_only_promises_pictures_when_the_file_for_them_is_there() -> None:
    tagged = {"id": "a/b-GGUF", "pipeline_tag": "image-text-to-text"}
    assert "pictures" in _abilities(tagged)
    without = {**tagged, "siblings": [{"rfilename": "b-Q4_0.gguf"}]}
    assert "pictures" not in _abilities(without)


def test_versions_in_folders_share_the_picture_file(tmp_path: Path) -> None:
    repo = tmp_path / "acme" / "big"
    first, second = repo / "Q4" / "big-Q4_0.gguf", repo / "Q8" / "big-Q8_0.gguf"
    helper = repo / "mmproj-F16.gguf"
    for file in (first, second, helper):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"x")
    assert library.projector_of(first) == library.projector_of(second) == helper
    library.delete(tmp_path, first)
    assert helper.exists() and not first.parent.exists()
    library.delete(tmp_path, second)
    assert list(tmp_path.iterdir()) == []


def test_projector_lookup_stays_inside_model_repo_folders(tmp_path: Path) -> None:
    root = tmp_path / "models"
    outside = tmp_path / "mmproj-outside.gguf"
    loose = root / "mmproj-loose.gguf"
    added_loose = root / "added" / "mmproj-added.gguf"
    top_model = root / "top.gguf"
    flat_model = root / "author" / "text.gguf"
    added_model = root / "added" / "Mine" / "mine.gguf"
    repo_model = root / "acme" / "vision" / "Q4" / "v.gguf"
    repo_proj = root / "acme" / "vision" / "mmproj-F16.gguf"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(b"x")
    top_model.parent.mkdir(parents=True, exist_ok=True)
    top_model.write_bytes(b"x")
    assert library.projector_of(top_model, root) is None

    for file in (
        loose, added_loose, flat_model, added_model, repo_model, repo_proj
    ):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"x")
    assert library.projector_of(top_model, root) == loose
    assert library.projector_of(flat_model, root) is None
    assert library.projector_of(added_model, root) is None
    assert library.projector_of(repo_model, root) == repo_proj
