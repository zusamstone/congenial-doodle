import asyncio
import base64
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import image_apps
from card import GraphicsCard, Stopped
from image_apps import (
    ImageAppError,
    ImageSettings,
    basic_workflow,
    fill_workflow,
    find_avoided,
    find_prompt,
)
from image_prompts import DEFAULTS
from image_recipes import advice
from tests.test_api import FakeEngine, client, engine, messages, new_chat, reply  # noqa: F401

GIB = 1024**3
PNG = b"\x89PNG\r\n\x1a\n fox"


class FakeApp:
    """An image app on a real port, which answers like the apps' own code does."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str, Any]] = []
        self.kind = "comfy"
        self.endless = False  # Works on the picture until it is stopped
        self.error: str | None = None
        self.jobs: dict[str, dict[str, Any]] = {}
        self.stopped = threading.Event()
        self.files: dict[str, list[str]] = {}  # In ComfyUI's folders
        self.held = 0  # Graphics memory of its model
        app = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self, method: str) -> None:
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                path = urlparse(self.path).path
                data = json.loads(body) if body else None
                app.asked.append((method, path, data))
                answer = app.answer(method, path, data)
                status = 200 if answer is not None else 404
                raw = answer if isinstance(answer, bytes) else json.dumps(answer or {}).encode()
                self.send_response(status)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                self._answer("GET")

            def do_POST(self) -> None:
                self._answer("POST")

            def log_message(self, *_: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def paths(self) -> list[str]:
        return [path for method, path, _ in self.asked if method == "POST"]

    def answer(self, method: str, path: str, data: Any) -> Any:
        return getattr(self, self.kind)(method, path, data)

    def nothing(self, *_: Any) -> Any:
        return None

    def comfy(self, method: str, path: str, data: Any) -> Any:
        if path == "/api/system_stats":
            card = {"type": "cuda", "torch_vram_total": self.held, "vram_free": 6 * GIB - self.held}
            devices = [card if self.held else {"type": "cpu"}]
            return {"system": {"comfyui_version": "0.50.0"}, "devices": devices}
        if path == "/api/models/checkpoints":
            return ["sd_turbo.safetensors", "sdxl.safetensors"]
        if path == "/api/object_info/KSampler":
            samplers = ["euler", "euler_ancestral", "dpmpp_2m"]
            return {"KSampler": {"input": {"required": {
                "sampler_name": [samplers, {}],
                "scheduler": ["COMBO", {"options": ["normal", "karras", "sgm_uniform"]}],
            }}}}
        if path.startswith("/api/models/"):
            return self.files.get(path.rpartition("/")[2], [])
        if path == "/api/prompt":
            messages = [["execution_error", {"exception_message": self.error}]]
            self.jobs[data["prompt_id"]] = {
                "prompt": [1, data["prompt_id"], data["prompt"], {}, ["7"]],
                "outputs": {} if self.error else {
                    "7": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}
                },
                "status": {"status_str": "error" if self.error else "success",
                           "messages": messages if self.error else []},
            }
            return {"prompt_id": data["prompt_id"]}
        if path == "/api/interrupt":
            self.stopped.set()
        if path.startswith("/api/history"):
            if self.endless and not self.stopped.is_set():
                return {}
            return self.jobs
        if path == "/api/queue":
            runs = self.endless and not self.stopped.is_set()
            running = [[1, job] for job in self.jobs] if runs else []
            return {"queue_running": running, "queue_pending": []}
        if path == "/api/view":
            return PNG
        return {} if path in ("/api/free", "/api/interrupt") else None

    def webui(self, method: str, path: str, data: Any) -> Any:
        if path == "/sdapi/v1/sd-models":
            return [{"title": "sdxl.safetensors [abc]"}]
        if path == "/sdapi/v1/options":
            return {"sd_model_checkpoint": "sd_xl_turbo.safetensors"}
        if path == "/sdapi/v1/samplers":
            return [{"name": name} for name in ("DPM++ 2M", "Euler a", "Euler")]
        if path == "/sdapi/v1/schedulers":
            return [{"name": "karras", "label": "Karras"},
                    {"name": "sgm_uniform", "label": "SGM Uniform"}]
        if path == "/internal/progress":
            return {"active": True, "progress": 0.5}
        if path == "/sdapi/v1/progress":
            return {"progress": 0, "current_task": None}
        if path == "/sdapi/v1/interrupt":
            self.stopped.set()
            return {}
        if path == "/sdapi/v1/txt2img":
            if self.endless:
                self.stopped.wait(10)
            return {"images": [base64.b64encode(PNG).decode()]}
        return {} if path.endswith(("load-checkpoint",)) else None


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeApp]:
    monkeypatch.setattr(image_apps, "CHECK_EVERY", 0.01)
    fake = FakeApp()
    yield fake
    fake.stopped.set()
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def connected(
    client: TestClient, app: FakeApp, engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    async def load(_services: Any, _db: Any, model: str, *_: Any, **_named: Any) -> None:
        await engine.load(model, None, None)

    monkeypatch.setattr("api.routes.models.load", load)  # There is no file of this model
    images = {"url": app.url, "describe": False}
    client.patch("/api/system/settings", json={"images": images}).raise_for_status()
    yield client
    client.delete("/api/images/workflow")
    client.patch("/api/system/settings", json={"images": {}})


def make(client: TestClient, chat: int, **body: Any) -> list[dict[str, Any]]:  # noqa: F811
    response = client.post(f"/api/chat/{chat}/picture", json=body)
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def test_only_this_pc() -> None:
    assert ImageSettings(url="localhost:8188/").url == "http://127.0.0.1:8188"
    assert ImageSettings(url=" ").url is None
    for url in (
        "http://192.168.1.5:8188", "https://example.com", "http://127.0.0.1@example.com",
        "file:///c:/x", "//server/share", "http://127.0.0.1:99999",
    ):
        with pytest.raises(ValidationError):
            ImageSettings(url=url)


def test_what_the_person_chose_counts_for_one_model() -> None:
    settings = ImageSettings(model="x", numbers={"x": {"steps": 3, "guidance": 0}})
    recipe = image_apps.recipe_for(settings)
    assert (recipe.steps, recipe.guidance, recipe.width) == (3, 0, 1024)
    turbo = image_apps.recipe_for(settings.model_copy(update={"model": "sd_turbo"}))
    assert (turbo.steps, turbo.guidance, turbo.width) == (4, 1, 512)


def test_finds_the_description_in_a_workflow() -> None:
    simple = basic_workflow("m", image_apps.recipe_for(ImageSettings()))
    assert find_prompt(simple) == [("2", "text")]
    filled = fill_workflow(simple, "a fox", 7, "blurry")
    assert filled["2"]["inputs"]["text"] == "a fox" and filled["3"]["inputs"]["text"] == "blurry"
    assert filled["5"]["inputs"]["seed"] == 7 and simple["2"]["inputs"]["text"] == ""

    # FLUX.2 and others: a guider in place of the sampler, and the text in a node of its own.
    flux = {
        "a": {"class_type": "SaveImage", "inputs": {"images": ["b", 0], "filename_prefix": "x"}},
        "b": {"class_type": "VAEDecode", "inputs": {"samples": ["c", 0], "vae": ["v", 0]}},
        "v": {"class_type": "VAELoader", "inputs": {"vae_name": "ae"}},
        "c": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["n", 0], "guider": ["g", 0], "latent_image": ["l", 0]}},
        "n": {"class_type": "RandomNoise", "inputs": {"noise_seed": 1}},
        "l": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": 1024, "height": 1024}},
        "g": {"class_type": "CFGGuider", "inputs": {
            "negative": ["neg", 0], "positive": ["pos", 0], "cfg": 1}},
        "neg": {"class_type": "CLIPTextEncode", "inputs": {"text": "bad"}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"text": ["s", 0], "clip": ["k", 0]}},
        "k": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen"}},
        "s": {"class_type": "PrimitiveStringMultiline", "inputs": {"value": "old"}},
    }
    assert find_prompt(flux) == [("s", "value")]
    assert find_avoided(flux) == [("neg", "text")]
    filled = fill_workflow(flux, "a fox", 9)
    assert filled["s"]["inputs"]["value"] == "a fox" and filled["n"]["inputs"]["noise_seed"] == 9
    assert filled["neg"]["inputs"]["text"] == "bad"
    assert fill_workflow(flux, "a fox", 9, "text")["neg"]["inputs"]["text"] == "bad, text"
    # Turned off this way in FLUX workflows. The description must not end up in both.
    flux["neg"] = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}}
    assert find_avoided(flux) == []
    with pytest.raises(ImageAppError, match="didn't find"):
        fill_workflow({"1": {"class_type": "SaveImage", "inputs": {}}}, "a fox", 1)


def test_makes_a_picture_and_another_version(
    connected: TestClient, app: FakeApp, engine: FakeEngine  # noqa: F811
) -> None:
    chat = new_chat(connected)
    events = make(connected, chat, content="A fox")
    assert [event["type"] for event in events] == ["user", "picture", "picture", "done"]
    message = events[-1]["message"]
    assert message["extra"]["made_with"] == "ComfyUI" and message["content"] == "A fox"
    url = f"/api/chat/{chat}/messages/{message['id']}/pictures/0"
    assert connected.get(url).content == PNG
    # The app was asked to free the card, but only after the picture.
    assert app.paths()[0] == "/api/prompt"

    again = make(connected, chat, description="A red fox")[-1]["message"]
    assert again["id"] == message["id"] and again["extra"]["versions"] == 2
    assert again["content"] == "A red fox"
    assert app.jobs.popitem()[1]["prompt"][2]["2"]["inputs"]["text"] == "A red fox"

    # Deleting something else must not take the pictures of older versions along.
    connected.delete(f"/api/chat/{new_chat(connected)}")
    assert connected.get(url).content == PNG
    # The chat model reads the description, and isn't shown a picture as its own words.
    reply(connected, chat, content="What did you make?")
    assert engine.requests[-1][-2]["role"] == "assistant"
    assert engine.requests[-1][-2]["content"].endswith("A red fox")


def test_the_chat_model_writes_the_description(
    connected: TestClient, app: FakeApp, engine: FakeEngine  # noqa: F811
) -> None:
    images = {"url": app.url, "describe": True, "style": "watercolor"}
    connected.patch("/api/system/settings", json={"images": images})
    chat = new_chat(connected)
    events = make(connected, chat, content="A fox")
    assert events[1]["stage"] == "describing"
    assert events[-1]["message"]["content"] == "Hello there"
    text = app.jobs.popitem()[1]["prompt"][2]["2"]["inputs"]["text"]
    assert text.startswith("Hello there, watercolor painting, ")
    assert events[-1]["message"]["extra"]["style"] == {"id": "watercolor", "name": "Watercolor"}
    make(connected, chat, content="Now at night", style="")
    assert "watercolor" not in app.jobs.popitem()[1]["prompt"][2]["2"]["inputs"]["text"]
    assert "Hello there" in engine.requests[-1][-1]["content"]

    engine.fail = True  # Then the person's own words have to do
    assert make(connected, chat, content="A cat")[-1]["message"]["content"] == "A cat"


def test_explains_errors(connected: TestClient, app: FakeApp) -> None:
    chat = new_chat(connected)
    app.error = "Allocation on device 0 would exceed allowed memory. (out of memory)"
    last = make(connected, chat, content="A fox")[-1]
    assert last["type"] == "error" and "ran out of memory" in last["error"]
    assert messages(connected, chat) == [("user", "A fox")]

    app.kind = "nothing"
    refused = connected.post(f"/api/chat/{chat}/picture", json={"content": "A fox"})
    assert refused.status_code == 502 and "not an image app" in refused.json()["detail"]
    assert connected.get("/api/images/").json()["connected"] is False
    connected.patch("/api/system/settings", json={"images": {}})
    assert connected.post(f"/api/chat/{chat}/picture", json={}).status_code == 409


def test_takes_over_the_newest_workflow(connected: TestClient, app: FakeApp) -> None:
    refused = connected.post("/api/images/workflow")
    assert refused.status_code == 502 and "Make one there first" in refused.json()["detail"]
    own = basic_workflow("own", image_apps.recipe_for(ImageSettings()))
    app.comfy("POST", "/api/prompt", {"prompt": own, "prompt_id": "mine"})
    assert connected.post("/api/images/workflow").json() == {"nodes": 7}
    assert connected.get("/api/images/").json()["has_workflow"] is True
    make(connected, new_chat(connected), content="A fox")
    used = app.jobs.popitem()[1]["prompt"][2]
    assert used["1"]["inputs"]["ckpt_name"] == "own" and used["2"]["inputs"]["text"] == "A fox"


def test_a_web_ui(connected: TestClient, app: FakeApp) -> None:
    app.kind = "webui"
    state = connected.get("/api/images/").json()
    assert state["models"] == ["sdxl.safetensors [abc]"] and not state["takes_workflows"]
    # The model that is chosen there is a fast one, and the app has names of its own.
    assert state["family"] == "SDXL Turbo" and state["recipe"]["steps"] == 4
    assert state["recipe"]["sampler"] == "Euler a"
    assert state["recipe"]["scheduler"] == "SGM Uniform"
    events = make(connected, new_chat(connected), content="A fox")
    assert events[-1]["message"]["extra"]["made_with"] == "The Stable Diffusion web UI"
    sent = next(data for _, path, data in app.asked if path == "/sdapi/v1/txt2img")
    assert (sent["sampler_name"], sent["scheduler"]) == ("Euler a", "SGM Uniform")
    paths = app.paths()
    # A model that was unloaded has to be put back first, or some of these apps fail.
    assert paths.index("/sdapi/v1/reload-checkpoint") < paths.index("/sdapi/v1/txt2img")


def test_recommends_and_keeps_what_the_person_chose(connected: TestClient, app: FakeApp) -> None:
    def choose(**numbers: Any) -> dict[str, Any]:
        images = {
            "url": app.url, "describe": False, "model": "sdxl.safetensors",
            "numbers": {"sdxl.safetensors": numbers},
        }
        connected.patch("/api/system/settings", json={"images": images}).raise_for_status()
        return connected.get("/api/images/").json()

    state = choose(steps=40, sampler="euler", scheduler="Karras")
    assert state["family"] == "SDXL" and state["recommended"]["sampler"] == "dpmpp_2m"
    assert state["recipe"] == {
        # That scheduler is from a web UI, so it doesn't count here.
        **state["recommended"], "steps": 40, "sampler": "euler", "scheduler": "karras",
    }
    make(connected, new_chat(connected), content="A fox")
    used = app.jobs.popitem()[1]["prompt"][2]["5"]["inputs"]
    assert (used["steps"], used["sampler_name"], used["scheduler"]) == (40, "euler", "karras")


def test_says_which_files_are_missing(connected: TestClient, app: FakeApp) -> None:
    app.files = {
        "diffusion_models": ["z_image_turbo_bf16.safetensors", "unknown.safetensors"],
        "text_encoders": ["sub\\qwen_3_4b_fp8.safetensors"],
    }
    [model] = connected.get("/api/images/").json()["separate"]
    assert model["family"] == "Z-Image Turbo"
    [piece] = model["missing"]
    assert (piece["file"], piece["folder"]) == ("ae.safetensors", "vae")

    own = basic_workflow("gone.safetensors", image_apps.recipe_for(ImageSettings()))
    app.comfy("POST", "/api/prompt", {"prompt": own, "prompt_id": "mine"})
    connected.post("/api/images/workflow").raise_for_status()
    state = connected.get("/api/images/").json()
    assert state["lost"] == ["checkpoints/gone.safetensors"] and state["recipe"] is None


@pytest.mark.parametrize(("message", "where", "expected"), [
    ("mat1 and mat2 shapes cannot be multiplied (77x768 and 2560x3840)", "KSampler",
     "The text encoder doesn't fit this model. It needs qwen_3_4b.safetensors."),
    ("Given groups=1, weight of size [512, 16, 3, 3], expected input[1, 4, 128, 128] to have "
     "16 channels, but got 4 channels instead", "VAEDecode", "It needs ae.safetensors."),
    ("You do not have CLIP state dict!", "", "without a text encoder. It needs qwen_3_4b"),
    ("Something else", "KSampler", "Something else"),
])
def test_explains_a_wrong_file(message: str, where: str, expected: str) -> None:
    needs = advice("z_image_turbo.safetensors", "sentences").needs
    assert expected in image_apps._explain("ComfyUI", message, needs, where)


async def test_stops_only_its_own_job(app: FakeApp) -> None:
    app.endless = True
    for kind, path in (("comfy", "/api/interrupt"), ("webui", "/sdapi/v1/interrupt")):
        app.kind = kind
        app.stopped.clear()
        made = await image_apps.connect(app.url)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.3):
                async for _ in made.make("A fox", "", ImageSettings(), None):
                    pass
        assert await made.release(free=True) is None
        assert path in app.paths()
        assert app.paths()[-1] in ("/api/free", "/sdapi/v1/unload-checkpoint")
    stop = next(data for _, path, data in app.asked if path == "/api/interrupt")
    assert stop["prompt_id"] in app.jobs


async def test_leaves_the_persons_own_job_alone(app: FakeApp) -> None:
    made = await image_apps.connect(app.url)
    app.endless, app.jobs["theirs"] = True, {}
    note = await made.release(free=True)
    assert note and "something else" in note
    assert "/api/free" not in app.paths() and "/api/interrupt" not in app.paths()


async def test_says_when_an_app_cannot_free_the_card(app: FakeApp) -> None:
    app.kind = "webui"
    made = await image_apps.connect(app.url)
    app.kind = "nothing"  # stable-diffusion.cpp has no address for it
    note = await made.release(free=True)
    assert note and "can't free the graphics card" in note


async def test_waits_until_the_memory_is_free(
    app: FakeApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.held = 5 * GIB
    made = await image_apps.connect(app.url)
    releasing = asyncio.create_task(made.release(free=True))
    await asyncio.sleep(0.3)
    assert "/api/free" in app.paths() and not releasing.done()
    app.held = GIB // 2
    assert await releasing is None

    monkeypatch.setattr(image_apps, "FREE_TIMEOUT", 0.05)
    app.held = 5 * GIB
    note = await (await image_apps.connect(app.url)).release(free=True)
    assert note and "still holds graphics memory" in note


def test_brings_the_chat_model_back(
    connected: TestClient, app: FakeApp, engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []

    async def load(_services: Any, _db: Any, model: str, *_: Any, **_named: Any) -> None:
        order.append("/api/free" if "/api/free" in app.paths() else "too early")
        await engine.load(model, None, None)

    monkeypatch.setattr("api.routes.models.load", load)
    asked = connected.get("/api/system/engine").json()
    assert asked["card"] is None
    chat = new_chat(connected)
    make(connected, chat, content="A fox")
    # A message that comes while the model is away waits for it.
    reply(connected, chat, content="Hello")
    assert order == ["/api/free"] and engine.model == asked["model"]

    app.error = "It broke"
    make(connected, chat, content="A cat")
    reply(connected, chat, content="Hello")
    assert len(order) == 2 and engine.status == "ready"


async def test_stop_in_the_note_ends_the_picture(app: FakeApp) -> None:
    app.endless = True
    made = await image_apps.connect(app.url)
    card = GraphicsCard()
    turn = await card.take("job", "Making a picture")
    asyncio.get_running_loop().call_later(0.2, card.stop)
    steps = made.make("A fox", "", ImageSettings(), None)
    with pytest.raises(Stopped):
        while await turn.run(anext(steps, None)):
            pass
    await made.release(free=False)
    assert "/api/interrupt" in app.paths()


def test_converts_the_request_for_the_model(
    connected: TestClient, app: FakeApp, engine: FakeEngine  # noqa: F811
) -> None:
    def text(node: str) -> str:
        return app.jobs.popitem()[1]["prompt"][2][node]["inputs"]["text"]

    images = {"url": app.url, "model": "ponyXL.safetensors", "styles": [
        {"id": "mine", "name": "Mine", "words": "ink", "avoid": "color"}
    ]}
    connected.patch("/api/system/settings", json={"images": images}).raise_for_status()
    reads = connected.get("/api/images/").json()["reads"]
    assert reads == {"model": "ponyXL.safetensors", "kind": "pony", "sure": True}
    chat = new_chat(connected)
    make(connected, chat, content="A fox", style="mine")
    assert engine.requests[-1][0]["content"] == DEFAULTS["pony"].instruction
    assert "ink" in engine.requests[-1][1]["content"]
    assert text("2").startswith("score_9, ") and app.jobs == {}
    make(connected, chat)  # Again, in the same style
    assert text("3") == "color"

    # The person knows better, and changed the instruction.
    images |= {"kinds": {"ponyXL.safetensors": "sentences"},
               "wordings": {"sentences": {"instruction": "Rhyme."}}}
    connected.patch("/api/system/settings", json={"images": images}).raise_for_status()
    assert connected.get("/api/images/").json()["reads"]["kind"] == "sentences"
    choices = connected.get("/api/images/choices").json()
    assert choices["kinds"]["sentences"]["instruction"] == "Rhyme."
    assert choices["defaults"]["sentences"]["instruction"] != "Rhyme."
    assert [style["id"] for style in choices["styles"]] == ["mine"]
    make(connected, chat, content="A cat", style="")
    assert engine.requests[-1][0]["content"] == "Rhyme."
    assert text("2") == "Hello there"
