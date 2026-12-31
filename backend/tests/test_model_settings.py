"""Leaving room on the graphics card, guessing ahead, and testing the speed."""
import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import library
from engine import runtime
from engine.runtime import EngineError
from engine.server import Engine, measured_memory
from hub import client as hub
from hub import fit
from hub.gguf import read_shape
from services import ChatStyle, ReplyStyle
from tests.test_api import FakeEngine, chosen_in, client, engine, new_chat, reply  # noqa: F401
from tests.test_gguf import LLAMA, header
from utils.hardware_detection import HardwareInfo
from utils.portable_paths import get_models_dir

MODEL = header(arch="llama", **LLAMA)
SIZE = int(4.9e9)


def shape() -> Any:
    return read_shape(MODEL)


def put(root: Path, name: str, data: bytes = MODEL) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_more_room_on_the_card_means_fewer_layers(laptop: HardwareInfo) -> None:
    def layers(gb: int) -> float:
        return fit.estimate(
            SIZE, laptop, None, 8192, shape(), reserve=gb * fit.GIB
        ).gpu_share

    assert layers(1) == 1 and layers(1) > layers(2) > layers(3) > layers(4) > 0


def test_a_helper_takes_memory_on_the_card(laptop: HardwareInfo) -> None:
    def memory(helper: int | None) -> int:
        return fit.estimate(SIZE, laptop, None, 4096, shape(), helper=helper).gpu_memory

    assert memory(0) == memory(None) + fit.GUESS_BUFFER
    assert memory(100) == memory(0) + 100


def test_room_only_counts_while_the_app_chooses_the_layers(
    tmp_path: Path, laptop: HardwareInfo
) -> None:
    path = put(tmp_path, "a/b/m-8B.gguf")

    def share(**how: Any) -> fit.Estimate:
        return library.estimate(path, SIZE, laptop, 8192, library.HowToRun(**how))

    assert share(gpu_free=4).gpu_share < 1
    assert share(gpu_free=4, gpu_layers=32) == share(gpu_layers=32)


@pytest.mark.parametrize(
    ("file", "model", "helps"),
    [
        ("MTP/mtp-gemma-4-12b-it-Q8_0.gguf", "gemma-4-12b-it-Q4_K_M.gguf", True),
        ("mtp-gemma-4-12b-it.gguf", "gemma-4-12B-it-UD-Q4_K_M.gguf", True),
        ("mtp-Q8_0.gguf", "anything-Q4_K_M.gguf", True),
        ("mtp-gemma-4-1.gguf", "gemma-4-12b-it-Q4_K_M.gguf", False),
        ("mtp-gemma-4-E2B-it.gguf", "gemma-4-12b-it-Q4_K_M.gguf", False),
        ("gemma-4-12b-it-Q8_0.gguf", "gemma-4-12b-it-Q4_K_M.gguf", False),
    ],
)
def test_a_helper_must_have_the_name_of_the_model(file: str, model: str, helps: bool) -> None:
    assert fit.helps(file, model) is helps


def test_finds_the_helper_beside_a_model_and_deletes_it_with_the_last_one(
    tmp_path: Path, laptop: HardwareInfo
) -> None:
    root = tmp_path.resolve()
    first = put(root, "a/b/big-8B-Q4_K_M.gguf")
    second = put(root, "a/b/big-8B-Q8_0.gguf")
    other = put(root, "a/b/small-1B-Q4_K_M.gguf")
    helper = put(root, "a/b/MTP/mtp-big-8B-Q8_0.gguf")
    assert library.guess_helper(first, root) == helper == library.guess_helper(second, root)
    assert library.guess_helper(other, root) is None
    assert len(library.list_models(root, laptop)) == 3, "The helper isn't a model"
    library.delete(root, first)
    assert helper.is_file()
    library.delete(root, second)
    assert not helper.parent.exists() and other.is_file()


def test_the_best_helper_comes_first() -> None:
    names = ["MTP/mtp-m-BF16.gguf", "mtp-m.gguf", "MTP/mtp-m-Q8_0.gguf", "MTP/mtp-m-Q4_0.gguf"]
    files = [{"rfilename": name, "size": 5} for name in [*names, "m-Q4_0.gguf"]]
    found = [file["path"] for file in hub.find_guessers(files)]
    assert found == [names[2], names[1], names[3], names[0]]


def test_adds_up_a_model_and_its_helper() -> None:
    log = "\n".join([
        "loading model tensors", "x: CUDA0 model buffer size = 1.00 MiB",
        "loading model tensors", "offloaded 9/10 layers to GPU",
        "x: CUDA0 model buffer size = 100.00 MiB", "r: CUDA0 compute buffer size = 10.00 MiB",
        "loading model tensors", "offloaded 4/4 layers to GPU",
        "x: CUDA0 model buffer size = 20.00 MiB", "r: CUDA0 compute buffer size = 5.00 MiB",
        "r: CUDA0 compute buffer size = 6.00 MiB",
    ])
    assert measured_memory(log, 2) == {
        "gpu": 136 * 2**20, "ram": 0, "gpu_layers": 9, "layers": 10,
    }


class Started(Engine):
    """An engine that only notes how it would be started."""

    def __init__(self, fails_with: str = "") -> None:
        super().__init__()
        self.starts: list[tuple[bool, Path | None]] = []
        self.fails_with = fails_with

    async def _prepare(self, _hardware: Any) -> None:
        pass

    async def _learn(self, _has_projector: bool) -> None:
        pass

    async def _start(self, *_: Any) -> None:
        self.starts.append((self.guesses, self._helper))
        if self.guesses and self.fails_with:
            raise EngineError(self.fails_with)


def test_goes_on_without_guessing_when_that_fails(
    tmp_path: Path, laptop: HardwareInfo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "has_option", lambda _: True)
    monkeypatch.setattr(runtime, "installed", lambda: None)
    path = put(tmp_path, "a/b/m-8B.gguf")

    def load(started: Started, guess: bool = True) -> list[tuple[bool, Path | None]]:
        asyncio.run(started.load("a/b/m-8B.gguf", path, laptop, 4096, guess_ahead=guess))
        assert started.status == "ready"
        return started.starts

    assert load(Started()) == [(False, None)], "Nothing to guess with"
    helper = put(tmp_path, "a/b/mtp-m-8B.gguf").resolve()
    assert load(Started(), False) == [(False, None)]
    assert load(Started()) == [(True, helper)]
    broken = Started("no")
    assert load(broken) == [(True, helper), (False, helper)] and not broken.guesses


def test_starts_the_engine_with_what_was_chosen(
    tmp_path: Path, laptop: HardwareInfo, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []

    def start(command: list[str], **_: Any) -> None:
        commands.append(command)
        raise OSError("not now")

    monkeypatch.setattr("engine.server.subprocess.Popen", start)
    monkeypatch.setattr(runtime, "installed", lambda: {"server": "x/llama-server"})
    monkeypatch.setattr(Started, "_start", Engine._start)
    path = put(tmp_path, "a/b/m-8B.gguf")
    helper = put(tmp_path, "a/b/mtp-m-8B.gguf").resolve()

    def command(known: bool, **how: Any) -> str:
        commands.clear()
        monkeypatch.setattr(runtime, "has_option", lambda _: known)
        with pytest.raises(EngineError):
            asyncio.run(Started().load("a/b/m-8B.gguf", path, laptop, 4096, **how))
        return " ".join(commands[0])

    chosen = command(True, gpu_free=3, guess_ahead=True)
    assert "--fit-target 3072" in chosen
    assert f"--spec-type draft-mtp --model-draft {helper}" in chosen
    for plain in (command(True), command(False, gpu_free=3, guess_ahead=True)):
        assert "--fit-target" not in plain and "--spec" not in plain
    # The engine doesn't look for room when the layers are given.
    assert "--fit-target" not in command(True, gpu_free=3, gpu_layers=5)


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch, laptop: HardwareInfo) -> str:
    monkeypatch.setattr("library.size_of", lambda *_: SIZE)
    monkeypatch.setattr("services.get_hardware_info", lambda: laptop)
    monkeypatch.setattr("api.routes.models.memory_available", lambda: 60 * 2**30)
    name = "acme/rooms/rooms-8B-Q4_K_M.gguf"
    put(get_models_dir(), name)
    return name


def test_says_what_each_length_costs(client: TestClient, model: str) -> None:  # noqa: F811
    where = {"params": {"model": model}}
    shown = client.get("/api/models/settings", **where).json()
    lengths = {one["tokens"]: one["gpu_share"] for one in shown["lengths"]}
    assert max(lengths) == 131072 and lengths[8192] == 1 > lengths[32768] > lengths[131072]
    assert shown["estimate"]["gpu_share"] == lengths[shown["defaults"]["context"]]
    assert shown["defaults"]["top_k"] == 40 and shown["defaults"]["repeat_penalty"] == 1
    assert shown["gpu_total"] == 8 * fit.GIB and shown["guesser"] is None
    preview = client.post("/api/models/settings/preview", json={"gpu_free": 4}, **where).json()
    assert preview["estimate"]["gpu_share"] < 1
    assert client.put("/api/models/settings", json={"gpu_free": 0}, **where).status_code == 422
    # The list of models agrees with the panel.
    client.put("/api/models/settings", json={"gpu_free": 4}, **where)
    listed = {m["id"]: m for m in client.get("/api/models/").json()}
    assert listed[model]["gpu_share"] == preview["estimate"]["gpu_share"]


def test_looks_for_a_helper_on_the_hub(
    client: TestClient, model: str, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    file = {"path": "MTP/mtp-rooms-8B-Q8_0.gguf", "size": 7}
    asked = []

    async def helpers(repo_id: str) -> list[dict[str, Any]]:
        asked.append(repo_id)
        return [{"path": "MTP/mtp-other-8B.gguf", "size": 5}, file]

    async def offline(_: str) -> None:
        raise hub.HubError("offline")

    where = {"params": {"model": model}}
    monkeypatch.setattr(hub, "guess_helpers", helpers)
    assert client.get("/api/models/settings/helper", **where).json() == {
        "repo_id": "acme/rooms", "variant": file["path"], "size": 7,
    }
    assert asked == ["acme/rooms"]
    monkeypatch.setattr(hub, "guess_helpers", offline)
    assert client.get("/api/models/settings/helper", **where).json() is None


class Timed(FakeEngine):
    """Writes faster with some settings, and notes what was loaded."""

    def __init__(self) -> None:
        super().__init__()
        self.loads: list[Any] = []

    async def load(self, model: str, _path: Any, _hardware: Any, *settings: Any) -> None:
        self.loads.append((model, *settings))
        self.model, self.status = model, "ready"
        self.guesses = settings[-1]
        if self.guesses is None:
            raise EngineError("broken")

    async def chat(self, _messages: Any, _sampling: Any) -> Any:
        yield {"text": "Once"}
        yield {"stats": {"tokens_per_second": 30.0 if self.guesses else 20.0}}

    async def unload(self) -> None:
        self.loads.append(None)
        self.model, self.status = None, "idle"


@pytest.fixture
def timed(client: TestClient) -> Timed:  # noqa: F811
    from main import app
    from services import get_services

    found = Timed()
    app.dependency_overrides[get_services]().engine = found
    return found


def test_tests_the_speed_and_saves_nothing(
    client: TestClient, model: str, timed: Timed  # noqa: F811
) -> None:
    timed.status = "idle"
    where = {"params": {"model": model}}
    client.put("/api/models/settings", json={}, **where)
    tested = client.post("/api/models/settings/test", json={"guess_ahead": True}, **where).json()
    assert tested == {
        "new": {"speed": 30, "guesses": True, "error": None},
        "saved": {"speed": 20, "guesses": False, "error": None},
    }
    # Another creativity runs the same way, so there is nothing to compare.
    alike = client.post("/api/models/settings/test", json={"temperature": 1}, **where).json()
    assert alike["saved"] is None and alike["new"]["speed"] == 20
    assert chosen_in(client.get("/api/models/settings", **where).json()["chosen"]) == {}
    assert timed.loads[-1] is None, "Nothing was loaded before, so nothing stays"


def test_does_not_test_while_a_model_is_in_use(
    client: TestClient, model: str, timed: Timed  # noqa: F811
) -> None:
    from main import app
    from services import get_services

    app.dependency_overrides[get_services]().card.holder = object()
    refused = client.post("/api/models/settings/test", json={}, params={"model": model})
    app.dependency_overrides[get_services]().card.holder = None
    assert refused.status_code == 409 and "in use" in refused.json()["detail"]
    assert timed.loads == []


def test_a_chat_keeps_every_choice_of_words_for_its_model(
    client: TestClient, engine: FakeEngine  # noqa: F811
) -> None:
    chat = new_chat(client)
    style = {"top_k": 10, "repeat_penalty": 1.1}
    client.put(f"/api/chat/{chat}/style", params={"model": engine.model}, json=style)
    reply(client, chat, content="Hi")
    assert engine.sampling["top_k"] == 10 and engine.sampling["repeat_penalty"] == 1.1
    other = client.get(f"/api/chat/{chat}/style", params={"model": "x"}).json()
    assert chosen_in(other) == {}


def test_reads_a_style_that_was_stored_before() -> None:
    old = ChatStyle.model_validate({"max_tokens": 300, "temperatures": {"a": 0.9, "b": 0.2}})
    assert old.for_model("a") == ReplyStyle(temperature=0.9, max_tokens=300)
    assert old.for_model("c") == ReplyStyle(max_tokens=300)
