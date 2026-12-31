"""Models in more than one folder, such as on several drives."""
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from engine.server import Engine
from hub import client as hub_client
from hub.downloads import DownloadManager
from services import AppSettings
from tests.test_api import FakeEngine, client, engine  # noqa: F401
from utils.hardware_detection import HardwareInfo
from utils.portable_paths import get_models_dir

NAME = "acme/Tiny-1B-GGUF/Tiny-1B-Q4_0.gguf"
SETTINGS = "/api/system/settings"


def _model(folder: Path, name: str = NAME) -> Path:
    file = folder / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"GGUF" + b"x" * 99)
    return file


@pytest.fixture
def app(client: TestClient) -> Iterator[TestClient]:  # noqa: F811
    yield client
    client.patch(SETTINGS, json={"models_dir": None, "model_folders": [], "download_dir": None})


def _listed(app: TestClient) -> dict[str, dict[str, Any]]:
    return {one["path"]: one for one in app.get("/api/models/").json()}


def test_uses_the_models_of_every_folder(
    app: TestClient, engine: FakeEngine, tmp_path: Path  # noqa: F811
) -> None:
    first, second = _model(tmp_path / "main"), _model(tmp_path / "other drive")
    _model(tmp_path / "other drive", "acme/Tiny-1B-GGUF/mmproj-F16.gguf")
    drive = str(tmp_path / "other drive")
    folders = {"models_dir": str(tmp_path / "main"), "model_folders": [drive]}
    assert app.patch(SETTINGS, json=folders).is_success
    found = _listed(app)
    assert set(found) >= {str(first), str(second)}
    assert found[str(first)]["id"] == NAME  # Choices for models from before stay valid
    model = found[str(second)]["id"]
    assert model != NAME and model.endswith(f":/{NAME}")
    assert found[str(second)]["folder"] == drive

    described = app.get("/api/models/settings", params={"model": model}).json()
    assert described["sees_pictures"] and described["path"] == str(second)
    assert app.post("/api/models/load", json={"model": model, "force": True}).is_success
    assert engine.model == model
    outside = model.replace(NAME, "../main/" + NAME)
    assert app.post("/api/models/load", json={"model": outside}).status_code == 404

    assert app.delete(f"/api/models/{model}").status_code == 204
    assert first.exists() and not second.exists() and (tmp_path / "other drive").is_dir()


def test_an_id_does_not_depend_on_the_order(tmp_path: Path, laptop: HardwareInfo) -> None:
    folders = [str(tmp_path / "a"), str(tmp_path / "b")]
    for folder in folders:
        _model(Path(folder))
    ids = [
        {m["path"]: m["id"] for m in AppSettings(
            models_dir=str(tmp_path / "main"), model_folders=order, lm_studio=False
        ).list_models(laptop)}
        for order in (folders, folders[::-1])
    ]
    assert ids[0] == ids[1] and len(set(ids[0].values())) == 2


def test_a_model_is_listed_once_when_folders_overlap(
    tmp_path: Path, laptop: HardwareInfo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    borrowed = _model(tmp_path / ".lmstudio/models")
    _model(tmp_path / "main")
    chosen = AppSettings(models_dir=str(tmp_path / "main"), model_folders=[str(tmp_path)])
    ids = [model["id"] for model in chosen.list_models(laptop)]
    assert sorted(ids) == [NAME, f"lm-studio:/{NAME}"]
    hidden = f"{chosen.prefix_of(tmp_path)}{borrowed.relative_to(tmp_path).as_posix()}"
    assert chosen.find_model(hidden) is None  # So it can't be deleted this way either


@pytest.mark.parametrize("missing", [True, False])
def test_a_folder_that_is_gone_does_not_hide_the_others(
    tmp_path: Path, laptop: HardwareInfo, monkeypatch: pytest.MonkeyPatch, missing: bool
) -> None:
    main, drive = tmp_path / "main", tmp_path / "drive"
    _model(main)
    if not missing:
        drive.mkdir()
        usual = Path.rglob

        def unplugged(self: Path, pattern: str) -> Any:
            if self == drive:
                raise OSError("The device is not ready")
            return usual(self, pattern)

        monkeypatch.setattr(Path, "rglob", unplugged)
    chosen = AppSettings(models_dir=str(main), model_folders=[str(drive)], lm_studio=False)
    assert [model["id"] for model in chosen.list_models(laptop)] == [NAME]


def test_says_why_a_folder_cannot_be_added(
    app: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "me")
    _model(tmp_path / "me/.lmstudio/models")
    (tmp_path / "main/inner").mkdir(parents=True)
    (tmp_path / "extra").mkdir()
    main, extra = str(tmp_path / "main"), str(tmp_path / "extra")
    assert app.patch(SETTINGS, json={"models_dir": main, "model_folders": [extra]}).is_success

    def refusal(folder: str) -> str:
        answer = app.patch(SETTINGS, json={"model_folders": [extra, folder]})
        assert answer.status_code == 422
        return answer.json()["detail"]

    assert refusal("relative") == "Enter the full path of the folder."
    assert "doesn't exist" in refusal(str(tmp_path / "nowhere"))
    assert "already" in refusal(main)
    assert "already" in refusal(str(tmp_path / "main/inner"))
    assert "already" in refusal(extra)
    assert "LM Studio" in refusal(str(tmp_path / "me/.lmstudio/models"))
    assert app.get(SETTINGS).json()["model_folders"] == [extra]


def test_describes_the_folders(app: TestClient, tmp_path: Path) -> None:
    main, extra = tmp_path / "main", tmp_path / "extra"
    extra.mkdir()
    changes = {"models_dir": str(main), "model_folders": [f'"{extra}"'], "download_dir": str(extra)}
    folders = app.patch(SETTINGS, json=changes).json()["folders"]
    assert [(one["path"], one["main"], one["downloads"], one["found"]) for one in folders] == [
        (str(main), True, False, True), (str(extra), False, True, True),
    ]
    assert folders[1]["free"] > 0
    extra.rmdir()
    gone = app.get(SETTINGS).json()["folders"][1]
    assert (gone["found"], gone["free"]) == (False, None)
    # Without the folder, downloads go to the main one again.
    folders = app.patch(SETTINGS, json={"model_folders": []}).json()["folders"]
    assert [(one["path"], one["downloads"]) for one in folders] == [(str(main), True)]


def test_a_folder_that_cannot_be_used_changes_nothing(app: TestClient, tmp_path: Path) -> None:
    (tmp_path / "file").write_text("")
    main = str(tmp_path / "main")
    assert app.patch(SETTINGS, json={"models_dir": main}).is_success
    bad = app.patch(SETTINGS, json={"models_dir": str(tmp_path / "file/models")})
    assert bad.status_code == 422
    assert app.get(SETTINGS).json()["models_dir"] == main


def test_adds_a_file_to_the_folder_for_new_models(app: TestClient, tmp_path: Path) -> None:
    app.patch(SETTINGS, json={"model_folders": [str(tmp_path)], "download_dir": str(tmp_path)})
    added = app.post(
        "/api/models/add", params={"name": "a.gguf", "model": "a.gguf"}, content=b"GGUF rest"
    ).json()
    file = tmp_path / "added/a/a.gguf"
    assert file.exists() and _listed(app)[str(file)]["id"] == added["id"]


def test_downloads_go_where_they_belong(
    app: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def details(*_: Any, **__: Any) -> dict[str, Any]:
        files = [{"path": name, "size": 103, "sha256": None}
                 for name in ("Tiny-1B-Q4_0.gguf", "mmproj-F16.gguf")]
        return {"variants": [{"name": "Q4_0", "files": files}]}

    started: list[Path] = []
    usual = DownloadManager.start

    def start(self: DownloadManager, repo: str, variant: str, files: Any, root: Path) -> Any:
        started.append(root)
        return usual(self, repo, variant, files, root)

    async def nothing(*_: Any) -> None:
        raise OSError("stopped")

    monkeypatch.setattr(hub_client, "details", details)
    monkeypatch.setattr(DownloadManager, "start", start)
    monkeypatch.setattr(DownloadManager, "_fetch", nothing)
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()

    def download() -> Path:
        body = {"repo_id": "acme/Tiny-1B-GGUF", "variant": "Q4_0"}
        assert app.post("/api/hub/downloads", json=body).status_code == 202
        return started[-1]

    folders = [str(a), str(b)]
    app.patch(SETTINGS, json={"model_folders": folders, "download_dir": str(a)})
    assert download() == a
    # An unfinished one continues where it is, also after choosing another folder.
    app.patch(SETTINGS, json={"download_dir": str(b)})
    assert download() == a
    for one in app.get("/api/hub/downloads").json():
        app.delete(f"/api/hub/downloads/{one['id']}")
    assert download() == b
    for one in app.get("/api/hub/downloads").json():
        app.delete(f"/api/hub/downloads/{one['id']}")
    # A missing part of a model goes beside the rest of it.
    file = _model(get_models_dir())
    try:
        assert download() == get_models_dir()
    finally:
        file.unlink()


async def test_the_engine_finds_the_picture_file_in_an_added_folder(
    tmp_path: Path, laptop: HardwareInfo, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = _model(tmp_path, "acme/Tiny-1B-GGUF/Q4_0/Tiny-1B-Q4_0.gguf")
    helper = _model(tmp_path, "acme/Tiny-1B-GGUF/mmproj-F16.gguf")
    # Not part of the model, because it isn't in its repository's folder.
    _model(tmp_path / "acme", "mmproj-other.gguf")
    engine = Engine()  # noqa: F811
    used: list[Any] = []

    async def start(*settings: Any) -> None:
        used.append(settings[-1])

    async def ready(_hardware: Any) -> None:
        pass

    monkeypatch.setattr(engine, "_prepare", ready)
    monkeypatch.setattr(engine, "_start", start)
    prefix = AppSettings(model_folders=[str(tmp_path)]).prefix_of(tmp_path)
    await engine.load(prefix + file.relative_to(tmp_path).as_posix(), file, laptop, 4096)
    assert used == [helper]
    helper.unlink()
    await engine.load(prefix + "flat.gguf", _model(tmp_path, "flat.gguf"), laptop, 4096)
    assert used == [helper, None]
