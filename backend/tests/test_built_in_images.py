import asyncio
import io
import json
import struct
import sys
import time
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import built_in_images
import image_apps
import image_models
from built_in_images import steps_done, why_failed
from engine import image_runtime
from engine.runtime import EngineError
from hub import fit
from image_apps import ImageSettings
from image_models import CATALOG, File, ImageModel
from tests.test_api import FakeEngine, client, engine, messages, new_chat  # noqa: F401
from tests.test_image_apps import PNG, make
from utils.hardware_detection import GPUInfo, HardwareInfo
from utils.portable_paths import get_image_engine_dir, get_models_dir

GIB = 1024**3
NAMES = [
    "sd-master-400a530-bin-Darwin-macOS-15.7-arm64.zip",
    "sd-master-400a530-bin-Linux-Ubuntu-24.04-x86_64.zip",
    "sd-master-400a530-bin-Linux-Ubuntu-24.04-x86_64-cuda12.zip",
    "sd-master-400a530-bin-Linux-Ubuntu-24.04-x86_64-rocm-7.2.zip",
    "sd-master-400a530-bin-Linux-Ubuntu-24.04-x86_64-vulkan.zip",
    "sd-master-400a530-bin-win-cpu-x64.zip",
    "sd-master-400a530-bin-win-cuda12-x64.zip",
    "sd-master-400a530-bin-win-rocm-7.1-x64.zip",
    "sd-master-400a530-bin-win-vulkan-x64.zip",
    "cudart-sd-bin-win-cu12-x64.zip",
]
# Behaves like sd-cli, as far as the app uses it.
PROGRAM = f"""#!{sys.executable}
import json, pathlib, sys, time
args = sys.argv[1:]
if args == ["--list-devices"]:
    print("CPU\\tSome processor")
    sys.exit()
named = dict(zip(args, args[1:]))
job = pathlib.Path(named["--output"]).parent
words = pathlib.Path(named["--prompt-file"]).read_text(encoding="utf-8")
here = pathlib.Path(__file__).parent
avoid = named.get("--negative-prompt-file")
(here / "asked.json").write_text(json.dumps({{
    "args": args, "prompt": words,
    "avoid": avoid and pathlib.Path(avoid).read_text(encoding="utf-8"),
}}))
print(f"  |====>     | 1/{{named['--steps']}} - 1.0s/it", flush=True)
if "wait" in words:
    time.sleep(60)
if "huge" in words:
    print("ggml: failed to allocate buffer")
    sys.exit(1)
pathlib.Path(named["--output"]).write_bytes({PNG!r})
"""


def _file(role: Any, name: str, size: int = 10) -> File:
    return File(role, "acme/images", "abc", name, size, "0" * 64)


SHARED = _file("reads", "reads.gguf")
MODELS = tuple(
    ImageModel(
        id=name, name=f"Model {name}", about="", license="MIT", page="https://example.com",
        kind="sentences", side=1024, files=(_file("draws", name), SHARED),
    )
    for name in ("one", "two")
)


def put(*files: File) -> Path:
    folder = get_models_dir() / image_models.FOLDER
    for file in files:
        path = file.place(folder)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * file.size)
    return folder


@pytest.fixture
def built_in(
    client: TestClient, engine: FakeEngine, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> Iterator[TestClient]:
    """The app with an engine and one model."""
    async def load(_services: Any, _db: Any, model: str, *_: Any, **_named: Any) -> None:
        await engine.load(model, None, None)

    monkeypatch.setattr("api.routes.models.load", load)
    monkeypatch.setattr(image_apps, "CHECK_EVERY", 0.02)
    monkeypatch.setattr(image_models, "CATALOG", MODELS)
    root = get_image_engine_dir()
    folder = root / "test"
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / image_runtime.PROGRAM
    program.write_text(PROGRAM, encoding="utf-8")
    program.chmod(0o755)
    info = {"version": image_runtime.TAG, "backend": "CPU", "program": str(program),
            "devices": [], "wanted": "auto"}
    (root / "current.json").write_text(json.dumps(info))
    put(*MODELS[0].files)
    client.patch("/api/system/settings", json={"images": {"describe": False}}).raise_for_status()
    yield client
    client.patch("/api/system/settings", json={"images": {}})
    (root / "current.json").unlink(missing_ok=True)
    for model in MODELS:
        image_models.delete(model, [get_models_dir() / image_models.FOLDER])


def asked() -> dict[str, Any]:
    return json.loads((get_image_engine_dir() / "test" / "asked.json").read_text())


posix = pytest.mark.skipif(sys.platform == "win32", reason="The stand-in is a script")


@posix
def test_makes_a_picture(built_in: TestClient) -> None:
    state = built_in.get("/api/images/").json()
    assert state["connected"] and state["built_in"] and state["reads"]["kind"] == "sentences"
    assert state["recipe"]["width"] == state["recommended"]["height"] == 512  # No card here
    assert "dpm++2m" in state["samplers"] and state["recipe"]["scheduler"] == ""
    assert state["recipe"]["sampler"] == ""
    chat = new_chat(built_in)
    events = make(built_in, chat, content="Een kat, é <lora:/etc/passwd:1> --help")
    message = events[-1]["message"]
    assert message["extra"]["made_with"] == "Congenial Doodle", events
    url = f"/api/chat/{chat}/messages/{message['id']}/pictures/0"
    assert built_in.get(url).content == PNG
    seen = asked()
    # Words from a chat are only ever in the file, and can't name files.
    assert seen["prompt"] == "Een kat, é  --help" and "--help" not in seen["args"]
    assert "--disable-image-metadata" in seen["args"] and seen["avoid"] is None
    folder = get_models_dir() / image_models.FOLDER / "acme" / "images"
    assert seen["args"][:4] == ["--diffusion-model", str(folder / "one"), "--llm",
                                str(folder / "reads.gguf")]
    assert not list(get_image_engine_dir().glob("job-*"))
    assert not (get_image_engine_dir() / "running.pid").exists()

    numbers = {MODELS[0].name: {"guidance": 5, "steps": 9, "scheduler": "karras"}}
    images = {"describe": False, "numbers": numbers, "style": "photo"}
    built_in.patch("/api/system/settings", json={"images": images})
    make(built_in, chat, content="A fox")
    seen = asked()
    assert "drawing" in seen["avoid"] and seen["args"][seen["args"].index("--steps") + 1] == "9"
    assert seen["args"][seen["args"].index("--scheduler") + 1] == "karras"


@posix
def test_says_why_and_lets_go(built_in: TestClient, engine: FakeEngine) -> None:  # noqa: F811
    chat = new_chat(built_in)
    engine.memory = {"gpu": 4 * GIB}
    last = make(built_in, chat, content="A huge fox")[-1]
    assert last["type"] == "error" and "isn't enough memory" in last["error"]
    assert messages(built_in, chat) == [("user", "A huge fox")]
    for _ in range(100):  # The chat model comes back in the background
        if engine.status == "ready":
            break
        time.sleep(0.02)
    assert engine.status == "ready"


@posix
async def test_stopping_ends_the_program(built_in: TestClient) -> None:
    from services import AppSettings, Services

    services = Services()
    settings = AppSettings()
    app = await built_in_images.open_app(services, settings)
    steps = app.make("wait", "", settings.images, None)
    async for step in steps:
        if step.get("progress"):
            break
    assert 0 < step["progress"] < 0.5
    process = services.image_engine.process
    assert process is not None and process.poll() is None
    await steps.aclose()
    assert await app.release(True) is None
    assert process.poll() is not None and services.image_engine.process is None


def test_needs_a_model_first(built_in: TestClient) -> None:
    image_models.delete(MODELS[0], [get_models_dir() / image_models.FOLDER])
    state = built_in.get("/api/images/").json()
    assert state["built_in"] and not state["connected"] and state["problem"] is None
    refused = built_in.post(f"/api/chat/{new_chat(built_in)}/picture", json={"content": "A fox"})
    assert refused.status_code == 409 and "Download an image model" in refused.json()["detail"]


def test_models_share_files(built_in: TestClient) -> None:
    def models() -> dict[str, Any]:
        found = built_in.get("/api/images/built-in").json()
        return {model["id"]: model for model in found["models"]}

    listed = models()
    assert listed["one"]["downloaded"] and listed["one"]["to_download"] == 0
    assert not listed["two"]["downloaded"] and listed["two"]["to_download"] == 10
    # The part that reads is a chat model by itself, but isn't there for chats.
    chatting = [model["id"] for model in built_in.get("/api/models/").json()]
    assert not any(image_models.FOLDER in name for name in chatting)
    folder = put(*MODELS[1].files)
    built_in.delete("/api/images/built-in/models/one").raise_for_status()
    assert SHARED.place(folder).is_file() and not MODELS[0].files[0].place(folder).exists()
    built_in.delete("/api/images/built-in/models/two").raise_for_status()
    assert not (folder / "acme").exists()
    assert built_in.delete("/api/images/built-in/models/three").status_code == 404


def test_downloads_only_what_is_missing(
    built_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hub import client as hub_client

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, content=b"x" * 10)

    monkeypatch.setattr(hub_client, "http_client", lambda **_: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    ))
    monkeypatch.setattr("hub.downloads._sha256", lambda *_: "0" * 64)
    wanted = {"repo_id": image_models.DOWNLOAD, "variant": "Model two"}
    assert built_in.post("/api/hub/downloads", json=wanted).json()["total"] == 10
    for _ in range(100):
        download = next(
            one for one in built_in.get("/api/hub/downloads").json()
            if one["variant"] == "Model two"
        )
        if download["status"] == "done":
            break
        time.sleep(0.02)
    assert download["status"] == "done", download
    assert seen == ["/acme/images/resolve/abc/two"]
    assert built_in.post("/api/hub/downloads", json=wanted).status_code == 409
    wanted["variant"] = "Something else"
    assert built_in.post("/api/hub/downloads", json=wanted).status_code == 404
    built_in.delete(f"/api/hub/downloads/{download['id']}").raise_for_status()
    assert (get_models_dir() / image_models.FOLDER / "acme/images/two").is_file()


def _safetensors(path: Path, names: list[str], **about: str) -> None:
    entries = {name: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for name in names}
    header = json.dumps({**entries, "__metadata__": about}).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")


def test_files_that_the_person_added(tmp_path: Path) -> None:
    folder = tmp_path / image_models.OWN_FOLDER
    whole = ["model.diffusion_model.a", "first_stage_model.b", "conditioner.c"]
    _safetensors(folder / "anime.safetensors", whole, **{"modelspec.architecture": "sdxl"})
    _safetensors(folder / "part.safetensors", whole[:1])
    (folder / "broken.safetensors").write_bytes(b"\xff" * 20)
    (folder / "empty.safetensors").write_bytes(b"")
    (folder / "other.gguf").write_bytes(b"GGUF")
    (folder / "notes.txt").write_text("x")
    found = {own.name: own for own in image_models.own_models([tmp_path])}
    assert set(found) == {"anime", "part", "broken", "empty", "other"}
    assert found["anime"].problem is None
    assert found["anime"].about == {"modelspec.architecture": "sdxl"}
    assert "one part" in (found["part"].problem or "")
    assert "damaged" in (found["broken"].problem or "")
    assert "damaged" in (found["empty"].problem or "")
    assert ".safetensors" in (found["other"].problem or "")
    assert image_models.find_own("own:anime.safetensors", [tmp_path]) == found["anime"]
    for bad in ("own:../anime.safetensors", "own://server/share.safetensors", "anime", "own:"):
        assert image_models.find_own(bad, [tmp_path]) is None


def test_the_list_is_sound() -> None:
    assert len({model.id for model in CATALOG}) == len({model.name for model in CATALOG}) == 5
    for file in {file for model in CATALOG for file in model.files}:
        assert len(file.sha256) == 64 and len(file.revision) == 40 and file.size > 10**8
    assert ImageSettings().uses_built_in() and not ImageSettings(url="localhost:1").uses_built_in()
    assert ImageSettings(url="localhost:1", source="built_in").uses_built_in()


def test_what_fits(laptop: HardwareInfo) -> None:
    def fits(hardware: HardwareInfo) -> dict[str, str]:
        return {
            model.id: fit.estimate_picture(model.needs(), hardware).fit for model in CATALOG
        }

    def card(gigabytes: float) -> HardwareInfo:
        return replace(laptop, gpus=[replace(laptop.gpus[0], vram_total=int(gigabytes * GIB))])

    assert fits(card(6))["flux2-klein-4b-q4"] == fit.GPU
    assert fits(card(6))["sdxl-base"] == fit.PARTIAL
    assert set(fits(card(12)).values()) == {fit.GPU}
    assert fits(card(4))["flux2-klein-4b-q4"] == fit.PARTIAL
    assert set(fits(replace(laptop, gpus=[])).values()) == {fit.CPU}
    small = replace(laptop, gpus=[], ram_total=4 * GIB)
    assert fits(small)["sdxl-base"] == fit.TOO_BIG
    listed = [image_models.to_dict(model, [], card(6)) for model in CATALOG]
    assert image_models.recommend(listed) == "flux2-klein-4b-q4"

    on_card = fit.estimate_picture(CATALOG[0].needs(), card(24))
    assert fit.room_beside(on_card, 4 * GIB, 16 * GIB, 0)
    assert not fit.room_beside(on_card, 4 * GIB, 3 * GIB, 16 * GIB)
    assert not fit.room_beside(on_card, 4 * GIB, None, 16 * GIB)
    in_memory = fit.estimate_picture(CATALOG[0].needs(), replace(laptop, gpus=[]))
    assert fit.room_beside(in_memory, 4 * GIB, None, 16 * GIB)
    assert not fit.room_beside(in_memory, 0, None, 1 * GIB)


def test_picks_a_build(laptop: HardwareInfo) -> None:
    def pick(hardware: HardwareInfo, *skip: str) -> Any:
        return image_runtime.pick_assets(NAMES, hardware, skip)

    windows = "sd-master-400a530-bin-win"
    cuda = ("CUDA", [f"{windows}-cuda12-x64.zip", "cudart-sd-bin-win-cu12-x64.zip"])
    assert pick(laptop) == cuda
    assert pick(replace(laptop, cuda_version=(13, 5))) == cuda
    assert pick(laptop, "CUDA") == ("Vulkan", [f"{windows}-vulkan-x64.zip"])
    assert pick(replace(laptop, cuda_version=(11, 8)))[0] == "Vulkan"
    old = replace(laptop, gpus=[replace(laptop.gpus[0], compute_capability=5.2)])
    assert pick(old)[0] == "Vulkan"
    amd = replace(laptop, gpus=[GPUInfo("Radeon", "AMD", 8 * GIB)])
    assert pick(amd)[0] == "Vulkan"
    assert pick(laptop, "CUDA", "Vulkan") == ("CPU", [f"{windows}-cpu-x64.zip"])
    linux = "sd-master-400a530-bin-Linux-Ubuntu-24.04-x86_64"
    assert pick(replace(laptop, os="Linux")) == ("Vulkan", [f"{linux}-vulkan.zip"])
    assert pick(replace(laptop, os="Linux", gpus=[])) == ("CPU", [f"{linux}.zip"])
    assert pick(replace(laptop, arch="arm64")) is None
    assert pick(replace(laptop, os="Darwin", arch="arm64"))[0] == "Metal"


@posix
async def test_installs_and_falls_back(
    laptop: HardwareInfo, monkeypatch: pytest.MonkeyPatch
) -> None:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as bundle:
        bundle.writestr("bin/sd-cli", PROGRAM)
    asked_for = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            assert request.url.path.endswith("master-1352-400a530")
            return httpx.Response(200, json={"assets": [
                {"name": name, "size": 1, "browser_download_url": f"https://files/{name}"}
                for name in NAMES
            ]})
        asked_for.append(request.url.path[1:])
        return httpx.Response(200, content=packed.getvalue())

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: real(
        transport=httpx.MockTransport(handler)
    ))
    engine = image_runtime.ImageEngine()  # noqa: F811
    info = await engine.prepare(replace(laptop, os="Linux"))
    # The stand-in only finds a processor.
    assert info["backend"] == "CPU" and [name[-10:] for name in asked_for] == [
        "vulkan.zip", "x86_64.zip"
    ]
    assert engine.state()["installed"] and engine.state()["backend"] == "CPU"
    left = [path.name for path in get_image_engine_dir().iterdir() if path.is_dir()]
    assert left == [f"{image_runtime.TAG}-cpu"]
    await engine.prepare(laptop)
    assert len(asked_for) == 2  # Only once
    # A new version of the app may need another engine.
    monkeypatch.setattr(image_runtime, "TAG", "master-9999-abcdef0")
    assert image_runtime.installed() is None

    monkeypatch.setattr(image_runtime, "pick_assets", lambda *_: None)
    with pytest.raises(EngineError, match="no ready-made build"):
        await engine.prepare(laptop)
    assert engine.state()["status"] == "error"
    await asyncio.sleep(0)
    (get_image_engine_dir() / "current.json").unlink()


def test_reads_the_log() -> None:
    log = (
        "  |#########         | 40/80 - 1.20GB/s\r  |====>     | 1/4 - 2.0s/it\r"
        "  |=========>| 3/4 - 2.0s/it\n  |==>  | 2/9 - 1.0it/s"
    )
    assert steps_done(log, 4) == 0.75 and steps_done("", 4) == 0
    assert "isn't enough memory" in why_failed("CUDA error: Out of memory")
    assert "Details are in" in why_failed("something else")


def test_paints_in_tiles_only_where_memory_is_short():
    six = 5 * fit.GIB  # What is free on a card with 6 GB
    assert fit.paints_in_tiles(1024, 1024, six)
    assert not fit.paints_in_tiles(1024, 1024, 8 * fit.GIB)
    assert not fit.paints_in_tiles(512, 512, fit.GIB)  # One tile has that size
