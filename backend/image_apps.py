"""
Makes pictures with an image app that the person runs on this PC.

Two ways to talk cover most of them. ComfyUI has its own. AUTOMATIC1111's web UI has one
that Forge, Forge Neo, SD.Next and others share. Neither says beforehand how much memory
a picture takes, but both can be asked to free the graphics card.
"""
import asyncio
import base64
import copy
import json
import random
import re
import uuid
from contextlib import suppress
from typing import (
    Any,
    AsyncGenerator,
    Awaitable,
    Callable,
    Dict,
    Iterator,
    List,
    Literal,
    Optional,
    Tuple,
)
from urllib.parse import urlparse

import httpx
from loguru import logger
from pydantic import BaseModel, Field, field_validator

from hub.fit import Estimate
from image_prompts import STARTER_STYLES, Kind, Reads, Style, Wording, guess, join
from image_recipes import (
    Numbers,
    Piece,
    Recipe,
    advice,
    files_of,
    missing,
)

# Where these apps are found unless the person changed it.
USUAL_PORTS = (8188, 8000, 7860, 7861, 8368, 1234)
_LOCAL = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "[::1]"}
MAX_PICTURE = 60 * 1024 * 1024
STOP_TIMEOUT = 120  # Some apps only stop after the step or picture they are at
FREE_TIMEOUT = 20  # The driver gives memory back a moment after the app let go of it
CHECK_EVERY = 0.5
_KEEPS = 1024**3  # What a program keeps on the card for itself, even without a model


class ImageAppError(Exception):
    """A problem with the image app, worded for the person."""


class NothingChosen(ImageAppError):
    """There is no image app or image model yet."""


async def _wait_for_memory(
    wanted: int, measure: Callable[[], Awaitable[Optional[int]]], timeout: float
) -> bool:
    """Wait until this much graphics memory is free. True as well if nobody can measure it."""
    deadline = asyncio.get_running_loop().time() + timeout
    while (free := await measure()) is not None and free < wanted:
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(CHECK_EVERY)
    return True


def local_address(value: str) -> str:
    """
    The address in one form, or ValueError. Only programs on this PC are allowed: what a
    person asks for in a chat must not leave it, and a setting must not reach other PCs.
    """
    text = value.strip()
    parsed = urlparse(text if "//" in text else f"http://{text}")
    host = _LOCAL.get((parsed.hostname or "").lower())
    if parsed.scheme != "http" or host is None or parsed.username is not None:
        raise ValueError("Enter an address on this PC, such as http://127.0.0.1:8188.")
    return f"http://{host}:{parsed.port or 80}"


class ImageSettings(BaseModel):
    """How pictures are made. What is None is decided by the app."""

    # None for the built-in generator, unless there is an address from before it existed.
    source: Optional[Literal["built_in", "app"]] = None
    built_in_model: str = Field("", max_length=500)  # Empty for the first one that is there
    url: Optional[str] = None
    model: str = Field("", max_length=500)  # Empty for the one that is chosen in the app
    numbers: Dict[str, Numbers] = Field(default_factory=dict, max_length=1000)  # By model
    # What kind a model is, by its name, where the app's guess was wrong.
    kinds: Dict[str, Kind] = Field(default_factory=dict, max_length=1000)
    wordings: Dict[Kind, Wording] = {}  # What the person changed about a kind
    styles: Optional[List[Style]] = Field(None, max_length=200)  # None for the starters
    style: str = Field("", max_length=50)  # The id of the one that new chats begin with
    describe: bool = True  # Whether the chat model writes the description
    make_room: bool = True  # Whether the chat model leaves the graphics card if needed

    @field_validator("url")
    @classmethod
    def _local(cls, value: Optional[str]) -> Optional[str]:
        return local_address(value) if value and value.strip() else None

    def uses_built_in(self) -> bool:
        return self.source == "built_in" or (self.source is None and not self.url)

    def all_styles(self) -> List[Style]:
        return STARTER_STYLES if self.styles is None else self.styles


def recipe_for(settings: ImageSettings, kind: Optional[Kind] = None) -> Recipe:
    """What suits the model, unless the person chose. Without `kind`, its name decides."""
    kind = kind or settings.kinds.get(settings.model) or guess(settings.model, {}).kind
    own = settings.numbers.get(settings.model, Numbers())
    return advice(settings.model, kind).recipe.model_copy(
        update=own.model_dump(exclude_none=True)
    )


def _plain(name: str) -> str:
    """One name for a sampler in all apps: dpmpp_2m, k_dpmpp_2m and DPM++ 2M are the same."""
    name = name.lower().replace("++", "pp").removeprefix("k_").replace("ancestral", "a")
    return re.sub(r"[^a-z0-9]", "", name)


def _named(wanted: str, names: List[str]) -> Optional[str]:
    return next((name for name in names if _plain(name) == _plain(wanted)), None)


def _picture(data: bytes) -> bytes:
    if len(data) > MAX_PICTURE or not data.startswith((b"\x89PNG", b"\xff\xd8\xff")):
        raise ImageAppError("The image app answered with something that isn't a PNG or JPEG.")
    return data


# Workflows of ComfyUI


def basic_workflow(model: str, recipe: Recipe) -> Dict[str, Any]:
    """The simplest workflow, for models that are one file, such as SDXL."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": model}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["1", 1]}},
        "4": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": recipe.width, "height": recipe.height, "batch_size": 1},
        },
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0],
                "latent_image": ["4", 0], "seed": 0, "steps": recipe.steps,
                "cfg": recipe.guidance, "sampler_name": recipe.sampler,
                "scheduler": recipe.scheduler, "denoise": 1,
            },
        },
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {
            "class_type": "SaveImage",
            "inputs": {"images": ["6", 0], "filename_prefix": "CongenialDoodle"},
        },
    }


_PROMPT_FIELDS = ("text", "prompt", "text_g", "text_l", "clip_l", "t5xxl", "string", "value")


def _links(node: Dict[str, Any], workflow: Dict[str, Any]) -> Iterator[Tuple[str, str]]:
    for name, value in node.get("inputs", {}).items():
        if isinstance(value, list) and len(value) == 2 and str(value[0]) in workflow:
            yield name, str(value[0])


def find_prompt(workflow: Dict[str, Any]) -> List[Tuple[str, str]]:
    """
    The fields that hold the description, as node and name. Starts at the nodes that show
    or save a picture and goes back to the nearest text, but never through a negative one.
    """
    used = {source for node in workflow.values() for _, source in _links(node, workflow)}
    return _nearest_text([key for key in workflow if key not in used], workflow)


def _nearest_text(level: List[str], workflow: Dict[str, Any]) -> List[Tuple[str, str]]:
    # What decides the picture is closer than a text for, say, a file's name.
    seen = set(level)
    while level:
        following = []
        for key in level:
            node = workflow[key]
            fields = [
                (key, name) for name in _PROMPT_FIELDS
                if isinstance(node.get("inputs", {}).get(name), str)
            ]
            if fields:
                return fields
            for name, source in _links(node, workflow):
                if not name.lower().startswith("neg") and source not in seen:
                    seen.add(source)
                    following.append(source)
        level = following
    return []


def find_avoided(workflow: Dict[str, Any]) -> List[Tuple[str, str]]:
    """The fields that hold what the picture shouldn't have, if this workflow has any."""
    for node in workflow.values():
        for name, source in _links(node, workflow):
            if name.lower().startswith("neg"):
                fields = _nearest_text([source], workflow)
                # Some get the description itself here, with its effect turned off.
                return [] if set(fields) & set(find_prompt(workflow)) else fields
    return []


def fill_workflow(
    workflow: Dict[str, Any], prompt: str, seed: int, avoid: str = ""
) -> Dict[str, Any]:
    """
    The workflow with this description, and a new seed so that it makes a new picture.
    `avoid` is added to what the workflow avoids already.
    """
    fields = find_prompt(workflow)
    if not fields:
        raise ImageAppError(
            "The app didn't find where the description goes in this ComfyUI workflow. Make a "
            "picture with a simpler one there, and take that workflow over in Settings."
        )
    filled = copy.deepcopy(workflow)
    for key, name in fields:
        filled[key]["inputs"][name] = prompt
    for key, name in find_avoided(workflow) if avoid else ():
        filled[key]["inputs"][name] = join(filled[key]["inputs"][name], avoid)
    for node in filled.values():
        for name in ("seed", "noise_seed"):
            if isinstance(node.get("inputs", {}).get(name), int):
                node["inputs"][name] = seed
    return filled


def _model_of(workflow: Dict[str, Any]) -> Tuple[str, str, str]:
    """The model of a workflow, the folder it is in, and what its text encoder is for."""
    inputs = [node.get("inputs", {}) for node in workflow.values()]
    kinds = [
        str(node.get("inputs", {}).get("type", "")) for node in workflow.values()
        if "CLIPLoader" in str(node.get("class_type"))
    ]
    kind = next((one for one in kinds if one not in ("", "stable_diffusion")), "")
    for field, folder in (("ckpt_name", "checkpoints"), ("unet_name", "diffusion_models")):
        for one in inputs:
            if isinstance(one.get(field), str):
                return one[field], folder, kind
    return "", "checkpoints", kind


def _outputs(entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The pictures of a finished run, those that were saved first."""
    found = [
        image for node in entry.get("outputs", {}).values() for image in node.get("images") or []
    ]
    return sorted(found, key=lambda image: image.get("type") != "output")


class Separate(BaseModel):
    """A model in ComfyUI that is only one part of what it needs."""

    model: str
    family: str
    missing: List[Piece]


class ImageApp:
    """One job in an image app. `make` starts it, and `release` always follows."""

    name = "The image app"

    def __init__(self, url: str) -> None:
        self._client = httpx.AsyncClient(
            base_url=url, trust_env=False, timeout=httpx.Timeout(30, connect=5)
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _ask(self, method: str, path: str, **request: Any) -> httpx.Response:
        try:
            response = await self._client.request(method, path, **request)
        except httpx.HTTPError as error:
            raise ImageAppError(
                f"{self.name} doesn't answer. Check that it is still open."
            ) from error
        if response.status_code == 401:
            raise ImageAppError(f"{self.name} asks for a password, which isn't supported.")
        return response

    async def _get(self, path: str, **request: Any) -> Any:
        response = await self._ask("GET", path, **request)
        try:
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise ImageAppError(f"{self.name} gave an answer that the app can't read.") from error

    async def models(self) -> List[str]:
        raise NotImplementedError

    async def ways(self) -> Tuple[List[str], List[str]]:
        """The samplers and the schedulers that the app has, by its own names."""
        return [], []

    async def recipes(self, model: str, kind: Kind, own: Numbers) -> Tuple[Recipe, Recipe]:
        """What is recommended, and what is used, with samplers that this app has."""
        advised = advice(model, kind).recipe
        with suppress(ImageAppError, AttributeError, KeyError, TypeError, IndexError):
            samplers, schedulers = await self.ways()
            advised = advised.model_copy(update={
                "sampler": _named(advised.sampler, samplers) or _named("euler", samplers) or "",
                "scheduler": _named(advised.scheduler, schedulers) or "",
            })
            # From another app, or from an extra that is gone.
            own = own.model_copy(update={
                "sampler": own.sampler if own.sampler in samplers else None,
                "scheduler": own.scheduler if own.scheduler in schedulers else None,
            })
        return advised, advised.model_copy(update=own.model_dump(exclude_none=True))

    async def separate(self) -> List["Separate"]:
        """Models that come without a text encoder and VAE, and which of these are missing."""
        return []

    async def lost(self, workflow: Dict[str, Any]) -> List[str]:
        """The files of a workflow that aren't there anymore, each as folder/name."""
        return []

    async def with_model(self, settings: ImageSettings) -> ImageSettings:
        """The settings with the name of the model that will be used, as far as it is known."""
        raise NotImplementedError

    async def estimate(self, settings: ImageSettings) -> Optional[Estimate]:
        """The memory that a picture takes, or None because most apps don't tell."""
        return None

    async def set_up(self) -> AsyncGenerator[Optional[float], None]:
        """Yields how far it is, if something has to be downloaded first."""
        return
        yield

    async def _about(self, model: str, folder: str = "checkpoints") -> Dict[str, Any]:
        """What the file of a model says about itself. Often that is nothing."""
        raise NotImplementedError

    async def reads(self, settings: ImageSettings, workflow: Optional[Dict[str, Any]]) -> Reads:
        """What the model that will be used understands."""
        folder, architecture = "checkpoints", ""
        if workflow is not None:
            model, folder, architecture = _model_of(workflow)
        else:
            model = (await self.with_model(settings)).model
        metadata: Dict[str, Any] = {}
        if model:
            with suppress(ImageAppError, AttributeError, TypeError, ValueError):
                metadata = dict(await self._about(model, folder))
        guessed = guess(model, metadata, architecture)
        if model in settings.kinds:
            return Reads(model=model, kind=settings.kinds[model], sure=True)
        return guessed

    def make(
        self, prompt: str, avoid: str, settings: ImageSettings,
        workflow: Optional[Dict[str, Any]],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Yields {progress}, from 0 to 1 or None when unknown, and then {picture}."""
        raise NotImplementedError

    async def _stop(self) -> bool:
        """End the job if it still runs. False if it goes on."""
        raise NotImplementedError

    async def _busy(self) -> bool:
        """Whether the app works on something that the person started there."""
        raise NotImplementedError

    async def _free(self) -> bool:
        """Take the model off the graphics card. False if the app can't."""
        raise NotImplementedError

    async def _memory(self) -> Tuple[Optional[int], Optional[int]]:
        """Graphics memory that the app holds, and what is free on the card."""
        raise NotImplementedError

    async def release(self, free: bool) -> Optional[str]:
        """End the job and free the card. Returns what the person should know, if anything."""
        try:
            if not await self._stop():
                return f"{self.name} couldn't stop, so it still uses the graphics card."
            if not free:
                return None
            if await self._busy():
                return f"{self.name} works on something else, so it keeps the graphics card."
            held, before = await self._memory()
            if not await self._free():
                return (
                    f"{self.name} can't free the graphics card by itself, so the chat model has "
                    "less room. Close it there when you're done with pictures."
                )
            if held is not None and before is not None and held > _KEEPS:
                async def measure() -> Optional[int]:
                    return (await self._memory())[1]

                if not await _wait_for_memory(before + (held - _KEEPS) // 2, measure, FREE_TIMEOUT):
                    return f"{self.name} still holds graphics memory, so replies may be slower."
            return None
        except ImageAppError as error:
            # Closed in the meantime, which frees the card too.
            logger.warning("While releasing the card: {}", error)
            return None
        finally:
            await self.close()


class ComfyUI(ImageApp):
    name = "ComfyUI"

    def __init__(self, url: str) -> None:
        super().__init__(url)
        self._job: Optional[str] = None

    async def models(self) -> List[str]:
        return [str(name) for name in await self._get("/api/models/checkpoints")]

    async def with_model(self, settings: ImageSettings) -> ImageSettings:
        model = settings.model or next(iter(await self.models()), "")
        return settings.model_copy(update={"model": model})

    async def _about(self, model: str, folder: str = "checkpoints") -> Dict[str, Any]:
        return await self._get(f"/api/view_metadata/{folder}", params={"filename": model})

    async def ways(self) -> Tuple[List[str], List[str]]:
        told = await self._get("/api/object_info/KSampler")
        fields = told["KSampler"]["input"]["required"]

        def options(name: str) -> List[str]:
            first, *more = fields[name]
            return [str(one) for one in (more[0]["options"] if first == "COMBO" else first)]

        return options("sampler_name"), options("scheduler")

    async def _files(self, *folders: str) -> Dict[str, List[str]]:
        found = await asyncio.gather(*(self._get(f"/api/models/{name}") for name in folders))
        return {
            name: [str(file) for file in files] for name, files in zip(folders, found, strict=True)
        }

    async def separate(self) -> List[Separate]:
        there = await self._files("diffusion_models", "text_encoders", "vae")
        found = []
        for model in there["diffusion_models"]:
            advised = advice(model, guess(model, {}).kind)
            if advised.family and advised.needs:
                found.append(Separate(
                    model=model, family=advised.family, missing=missing(advised.needs, there)
                ))
        return found

    async def lost(self, workflow: Dict[str, Any]) -> List[str]:
        files = files_of(workflow)
        there = await self._files(*sorted({folder for folder, _ in files}))
        return [f"{folder}/{name}" for folder, name in files if name not in there[folder]]

    async def last_workflow(self) -> Dict[str, Any]:
        """The newest workflow that made a picture, in the form that ComfyUI runs."""
        history = await self._get("/api/history", params={"max_items": 30})
        for entry in reversed(list(history.values())):
            workflow = entry["prompt"][2]
            if _outputs(entry) and find_prompt(workflow):
                return workflow
        raise ImageAppError(
            "ComfyUI hasn't made a picture from a text since it was started. Make one there "
            "first, and then try again."
        )

    async def make(
        self, prompt: str, avoid: str, settings: ImageSettings,
        workflow: Optional[Dict[str, Any]],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        if workflow is None:
            settings = await self.with_model(settings)
            if not settings.model:
                raise ImageAppError(
                    "ComfyUI has no model that is one file. Make a picture there first, and "
                    "take its workflow over in this app's settings."
                )
            kind = (await self.reads(settings, None)).kind
            own = settings.numbers.get(settings.model, Numbers())
            _, recipe = await self.recipes(settings.model, kind, own)
            workflow = basic_workflow(settings.model, recipe)
        model, _, architecture = _model_of(workflow)
        needs = advice(
            model, settings.kinds.get(model) or guess(model, {}, architecture).kind
        ).needs
        filled = fill_workflow(workflow, prompt, random.randrange(2**48), avoid)
        # Chosen here, so that the job can be stopped even if the answer never arrives.
        self._job = str(uuid.uuid4())
        response = await self._ask(
            "POST", "/api/prompt", json={"prompt": filled, "prompt_id": self._job}
        )
        if response.status_code != 200:
            self._job = None
            raise ImageAppError(_why_refused(response))
        self._job = response.json().get("prompt_id", self._job)
        yield {"progress": None}
        misses = 0
        while True:
            entry = (await self._get(f"/api/history/{self._job}")).get(self._job)
            if entry:
                break
            running, waiting = await self._queue()
            # Between the queue and the history there is a short moment.
            misses = 0 if self._job in running + waiting else misses + 1
            if misses > 5:
                self._job = None
                raise ImageAppError("ComfyUI dropped this picture. Was it cancelled there?")
            await asyncio.sleep(CHECK_EVERY)
        self._job = None
        pictures = _outputs(entry)
        if entry.get("status", {}).get("status_str") == "error" or not pictures:
            raise ImageAppError(_why_failed(entry, needs))
        shown = {name: pictures[0].get(name, "") for name in ("filename", "subfolder", "type")}
        response = await self._ask("GET", "/api/view", params=shown)
        yield {"picture": _picture(response.content)}

    async def _queue(self) -> Tuple[List[str], List[str]]:
        queue = await self._get("/api/queue")
        running, waiting = (
            [item[1] for item in queue.get(name, [])] for name in ("queue_running", "queue_pending")
        )
        return running, waiting

    async def _stop(self) -> bool:
        job, self._job = self._job, None
        if job is None:
            return True
        # Both name the job, so a picture that the person makes in ComfyUI goes on.
        await self._ask("POST", "/api/queue", json={"delete": [job]})
        for _ in range(int(STOP_TIMEOUT / CHECK_EVERY)):
            running, waiting = await self._queue()
            if job not in running + waiting:
                return True
            await self._ask("POST", "/api/interrupt", json={"prompt_id": job})
            await asyncio.sleep(CHECK_EVERY)
        return False

    async def _busy(self) -> bool:
        return any(await self._queue())

    async def _free(self) -> bool:
        response = await self._ask(
            "POST", "/api/free", json={"unload_models": True, "free_memory": True}
        )
        return response.status_code == 200

    async def _memory(self) -> Tuple[Optional[int], Optional[int]]:
        devices = (await self._get("/api/system_stats")).get("devices") or [{}]
        if devices[0].get("type") == "cpu":
            return None, None
        return devices[0].get("torch_vram_total"), devices[0].get("vram_free")


def _why_refused(response: httpx.Response) -> str:
    try:
        answer = response.json()
        details = [
            f"{node.get('class_type')}: {error.get('details') or error.get('message')}"
            for node in (answer.get("node_errors") or {}).values()
            for error in node.get("errors", [])
        ]
        reason = "; ".join(details) or answer["error"]["message"]
    except (ValueError, KeyError, TypeError, AttributeError):
        reason = f"error {response.status_code}"
    return f"ComfyUI can't run this workflow. {reason[:500]}"


def _why_failed(entry: Dict[str, Any], needs: List[Piece]) -> str:
    for kind, details in entry.get("status", {}).get("messages", []):
        if kind == "execution_interrupted":
            return "This picture was cancelled in ComfyUI."
        if kind == "execution_error":
            return _explain(
                ComfyUI.name, str(details.get("exception_message", "")), needs,
                str(details.get("node_type", "")),
            )
    return "ComfyUI finished without a picture."


# What the apps say when a file is missing or belongs to another model.
_FILE_PROBLEMS = [
    (r"clip input is invalid", "text encoder", "This model comes without a text encoder."),
    (r"vae is invalid|not have vae state dict", "VAE", "This model comes without a VAE."),
    (r"not have [\w. ]+ state dict", "text encoder", "This model comes without a text encoder."),
    (r"shapes cannot be multiplied", "text encoder", "The text encoder doesn't fit this model."),
    (r"expected input\[.*channels.*VAE", "VAE", "The VAE doesn't fit this model."),
]


def _explain(name: str, message: str, needs: List[Piece], where: str = "") -> str:
    if "out of memory" in message.lower() or "allocat" in message.lower():
        return (
            f"{name} ran out of memory. Try a smaller picture, or a smaller version of the "
            "image model."
        )
    for pattern, what, problem in _FILE_PROBLEMS:
        if re.search(pattern, f"{message}\n{where}", re.IGNORECASE | re.DOTALL):
            files = " and ".join(piece.file for piece in needs if piece.what == what)
            advised = f" It needs {files}." if files else (
                " The page you got it from says which one it needs."
            )
            return f"{name} couldn't make this picture. {problem}{advised}"
    return f"{name} couldn't make this picture. {message.strip()[:500]}"


class WebUI(ImageApp):
    """AUTOMATIC1111's web UI, and the apps that answer like it."""

    name = "The Stable Diffusion web UI"

    def __init__(self, url: str) -> None:
        super().__init__(url)
        self._job: Optional["asyncio.Task[httpx.Response]"] = None
        self._id = f"task(congenial-{uuid.uuid4().hex[:12]})"

    async def models(self) -> List[str]:
        return [str(model["title"]) for model in await self._get("/sdapi/v1/sd-models")]

    async def with_model(self, settings: ImageSettings) -> ImageSettings:
        if settings.model:
            return settings
        with suppress(ImageAppError, AttributeError):
            options = await self._get("/sdapi/v1/options")
            chosen = str(options.get("sd_model_checkpoint") or "")
            return settings.model_copy(update={"model": chosen})
        return settings

    async def ways(self) -> Tuple[List[str], List[str]]:
        samplers = [str(one["name"]) for one in await self._get("/sdapi/v1/samplers")]
        with suppress(ImageAppError):  # Old versions have none to choose
            told = await self._get("/sdapi/v1/schedulers")
            return samplers, [str(one.get("label") or one["name"]) for one in told]
        return samplers, []

    async def _about(self, model: str, folder: str = "checkpoints") -> Dict[str, Any]:
        # Lists models by their file's name, and only once its own page has shown them.
        name = re.sub(r" \[[0-9a-f]+\]$", "", model).replace("\\", "/").rpartition("/")[2]
        told = await self._get(
            "/sd_extra_networks/metadata",
            params={"page": "checkpoints", "item": name.rpartition(".")[0] or name},
        )
        return json.loads(told["metadata"]) if "metadata" in told else {}

    async def make(
        self, prompt: str, avoid: str, settings: ImageSettings,
        workflow: Optional[Dict[str, Any]],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        # Some keep an unloaded model in system memory and fail unless told to put it back.
        # Others do that by themselves and don't know this address.
        await self._ask("POST", "/sdapi/v1/reload-checkpoint", timeout=600)
        reads = await self.reads(settings, None)
        own = settings.numbers.get(reads.model, Numbers())
        _, recipe = await self.recipes(reads.model, reads.kind, own)
        body: Dict[str, Any] = {
            "prompt": prompt, "negative_prompt": avoid,
            "width": recipe.width, "height": recipe.height,
            "steps": recipe.steps, "cfg_scale": recipe.guidance, "seed": -1,
            "sampler_name": recipe.sampler or "Euler", "batch_size": 1, "n_iter": 1,
            "force_task_id": self._id,
        }
        if recipe.scheduler:
            body["scheduler"] = recipe.scheduler
        if settings.model:
            body["override_settings"] = {"sd_model_checkpoint": settings.model}
            # Otherwise it loads the other model again after every picture.
            body["override_settings_restore_afterwards"] = False
        self._job = asyncio.create_task(
            self._ask("POST", "/sdapi/v1/txt2img", json=body, timeout=httpx.Timeout(None))
        )
        yield {"progress": None}
        while not self._job.done():
            await asyncio.wait([self._job], timeout=CHECK_EVERY)
            if not self._job.done():
                share, _ = await self._progress()
                yield {"progress": share or None}
        response = self._job.result()
        self._job = None
        try:
            answer = response.json()
        except ValueError:
            answer = {}
        images = answer.get("images") if isinstance(answer, dict) else None
        if response.status_code != 200 or not images:
            reason = answer.get("errors") or answer.get("detail") or answer.get("error") or ""
            needs = advice(reads.model, reads.kind).needs
            raise ImageAppError(_explain(self.name, str(reason), needs))
        try:
            data = base64.b64decode(images[0].rpartition(",")[2], validate=True)
        except ValueError:
            data = b""
        yield {"picture": _picture(data)}

    async def _progress(self) -> Tuple[Optional[float], Optional[bool]]:
        """How far this job is, and whether it is the one that runs, as far as the app says."""
        with suppress(ImageAppError, AttributeError, TypeError, ValueError):
            # The other address has a field for the running job, but it is always empty.
            told = (await self._ask(
                "POST", "/internal/progress", json={"id_task": self._id, "live_preview": False}
            )).json()
            if isinstance(told.get("active"), bool):
                return float(told.get("progress") or 0), told["active"]
        return await self._share(), None

    async def _share(self) -> Optional[float]:
        """How far the app is with whatever it does. 0 when that is nothing."""
        with suppress(ImageAppError, AttributeError, TypeError, ValueError):
            told = await self._get("/sdapi/v1/progress", params={"skip_current_image": True})
            return min(1.0, float(told.get("progress") or 0))
        return None

    async def _stop(self) -> bool:
        job, self._job = self._job, None
        if job is None or job.done():
            return True
        for _ in range(int(STOP_TIMEOUT / 2)):
            _, runs = await self._progress()
            if runs is not False:  # Otherwise that would stop a picture of the person's own
                await self._ask("POST", "/sdapi/v1/interrupt")
            await asyncio.wait([job], timeout=2)
            if job.done():
                job.exception()  # Nobody needs the answer anymore
                return True
        job.cancel()
        return False

    async def _busy(self) -> bool:
        return bool(await self._share())

    async def _free(self) -> bool:
        response = await self._ask("POST", "/sdapi/v1/unload-checkpoint", timeout=60)
        return response.is_success

    async def _memory(self) -> Tuple[Optional[int], Optional[int]]:
        with suppress(ImageAppError, AttributeError, KeyError, TypeError, ValueError):
            cuda = (await self._get("/sdapi/v1/memory")).get("cuda") or {}
            held, free = cuda["reserved"]["current"], cuda["system"]["free"]
            return int(held), int(free)
        return None, None


async def connect(url: str) -> ImageApp:
    """Find out which app is at this address."""
    comfy = ComfyUI(url)
    try:
        try:
            stats = (await comfy._ask("GET", "/api/system_stats")).json()
            if "comfyui_version" in (stats.get("system") or {}):
                return comfy
        except (ValueError, AttributeError):
            pass
    except ImageAppError as error:
        await comfy.close()
        raise ImageAppError(f"No image app answers at {url}. Is it open?") from error
    except BaseException:
        await comfy.close()
        raise
    await comfy.close()
    web = WebUI(url)
    try:
        await web.models()
        return web
    except ImageAppError as error:
        page = ""
        with suppress(ImageAppError):
            page = (await web._ask("GET", "/")).text.lower()
        await web.close()
        if "asks for a password" in str(error):
            raise
        if "gradio" in page:
            raise ImageAppError(
                "This image app was started without its API. Add --api to COMMANDLINE_ARGS in "
                "its webui-user.bat, and start it again."
            ) from error
        raise ImageAppError(
            f"There is a program at {url}, but not an image app that this app knows."
        ) from error
    except BaseException:
        await web.close()
        raise


async def _name_at(port: int) -> Optional[Tuple[str, str]]:
    url = f"http://127.0.0.1:{port}"
    try:
        app = await asyncio.wait_for(connect(url), 4)
    except (ImageAppError, TimeoutError):
        return None
    await app.close()
    return url, app.name


async def find() -> List[Dict[str, str]]:
    """Image apps that are open now, at the addresses they usually have."""
    found = await asyncio.gather(*map(_name_at, USUAL_PORTS))
    return [{"url": app[0], "name": app[1]} for app in found if app]
