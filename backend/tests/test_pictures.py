from pathlib import Path

import library
from hub.client import find_projector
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
    library.delete(tmp_path, folder / "a-Q4_K_M.gguf")
    assert (folder / "mmproj-F16.gguf").exists()
    library.delete(tmp_path, folder / "b-Q8_0.gguf")
    assert not folder.exists()
