"""The app's long-lived parts, shared by the API routes."""
import asyncio
import os
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import (
    Annotated,
    Any,
    AsyncIterator,
    Awaitable,
    Callable,
    Dict,
    List,
    Literal,
    Optional,
    Set,
    Tuple,
)

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

import image_models
import library
import lm_studio
from card import GraphicsCard, Turn
from database.db import async_session_maker
from database.models import Setting
from engine import image_runtime, outside
from engine.image_runtime import ImageEngine
from engine.runtime import EngineError
from engine.server import Engine
from hub import client
from hub.downloads import DownloadManager
from hub.fit import DEFAULT_CONTEXT
from image_apps import ImageSettings
from server_log import Record
from utils.hardware_detection import HardwareInfo, get_hardware_info
from utils.portable_paths import get_data_dir, get_models_dir

_SETTINGS_KEY = "app"
_WORKFLOW_KEY = "image-workflow"
_MODEL_PREFIX = "model:"
_CHAT_PREFIX = "chat:"


# Models that can't turn it off, or never think, ignore this.
NO_THINKING = {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
THINKING_TOKENS = {"brief": 500, "long": 3000}
IDLE_CHECK_SECONDS = 30
MAKE_ROOM_SECONDS = 15  # How long a driver may take to give memory back


def _full_path(value: str) -> str:
    path = Path(value.strip().strip('"')).expanduser()
    if not path.is_absolute():
        raise ValueError("Enter the full path of the folder.")
    return str(path)


class AppSettings(BaseModel):
    """Preferences that the person can change in the app."""

    models_dir: Optional[str] = None  # The main folder
    model_folders: List[str] = Field([], max_length=50)  # Others with models, on any drive
    download_dir: Optional[str] = None  # Which of model_folders gets new models, or the main one
    context: int = Field(DEFAULT_CONTEXT, ge=512, le=1_048_576)
    system_prompt: str = Field("", max_length=50_000)
    temperature: float = Field(0.7, ge=0, le=2)
    top_p: float = Field(0.95, gt=0, le=1)
    compact: bool = True  # Whether long chats are shortened with a summary
    compact_share: float = Field(0.8, ge=0.3, le=0.95)
    compact_tokens: Optional[int] = Field(None, ge=512, le=1_048_576)  # In place of the share
    compact_prompt: str = Field("", max_length=10_000)  # Empty for the app's own
    unload_after: Optional[int] = Field(30, ge=1, le=1440)  # Minutes, or never
    other_apps: bool = False  # Whether other programs on this PC may use the loaded model
    server_port: int = Field(8001, ge=1024, le=65535)  # Where other programs find the models
    server_log: Record = "off"  # What is kept of their requests
    lm_studio: bool = True  # Whether to use the models that LM Studio has on this PC
    images: ImageSettings = Field(default_factory=ImageSettings)  # The image app to use
    hf_token: str = Field("", max_length=500)  # Optional token for gated Hugging Face models
    # An engine that the person runs themselves on this PC, whose models are listed too
    outside_engine: Optional[
        Literal["ollama", "lm_studio", "strata", "basalt", "basalt_ada", "other"]
    ] = None
    outside_address: str = Field("", max_length=200)  # Empty for where it usually listens
    outside_key: str = Field("", max_length=500)  # Only for an engine that asks for one

    @field_validator("outside_address")
    @classmethod
    def _on_this_pc(cls, value: str) -> str:
        return outside.local_address(value) if value.strip() else ""

    def outside_place(self) -> Optional[outside.Place]:
        """The engine outside the app that is in use, or None."""
        if not self.outside_engine:
            return None
        address = self.outside_address or outside.KINDS[self.outside_engine].address
        return outside.Place(self.outside_engine, address, self.outside_key.strip())

    @field_validator("hf_token")
    @classmethod
    def _clean_token(cls, value: str) -> str:
        token = value.strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        return token

    @field_validator("models_dir", "download_dir")
    @classmethod
    def _absolute(cls, value: Optional[str]) -> Optional[str]:
        return _full_path(value) if value and value.strip() else None

    @field_validator("model_folders")
    @classmethod
    def _all_absolute(cls, value: List[str]) -> List[str]:
        return [_full_path(folder) for folder in value if folder.strip()]

    @model_validator(mode="after")
    def _agree(self) -> "AppSettings":
        """Keep every folder once, and downloads in a folder that is still there."""
        known = {os.path.normcase(self.models_path())}
        folders = []
        for folder in self.model_folders:
            if os.path.normcase(folder) not in known:
                known.add(os.path.normcase(folder))
                folders.append(folder)
        self.model_folders = folders
        if self.download_dir not in folders:
            self.download_dir = None
        return self

    def models_path(self) -> Path:
        """The main folder."""
        return Path(self.models_dir) if self.models_dir else get_models_dir()

    def own_folders(self) -> List[Path]:
        """The folders whose models the app may change: the main one, and those added."""
        return [self.models_path(), *map(Path, self.model_folders)]

    def download_path(self) -> Path:
        """The folder for new models."""
        return Path(self.download_dir) if self.download_dir else self.models_path()

    def image_folders(self) -> List[Path]:
        """Where the built-in image generator looks for models."""
        return image_models.folders(self.own_folders())

    def image_folder(self) -> Path:
        """The folder for new image models."""
        return self.download_path() / image_models.FOLDER

    def lm_studio_path(self) -> Optional[Path]:
        """LM Studio's folder, unless its models are in the models folder already."""
        folder = lm_studio.models_folder() if self.lm_studio else None
        if folder is None or folder.resolve().is_relative_to(self.models_path().resolve()):
            return None
        return folder

    def prefix_of(self, folder: Path) -> str:
        """What the ids of the models in one of the app's own folders start with."""
        return "" if folder == self.models_path() else library.prefix_for(folder)

    def _roots(self) -> Dict[str, Path]:
        """Every folder with models, by what the ids of its models start with."""
        found = {"": self.models_path()}
        if other := self.lm_studio_path():
            found[lm_studio.PREFIX] = other
        known = {folder.resolve() for folder in found.values()}
        for folder in map(Path, self.model_folders):
            if folder.resolve() not in known:
                known.add(folder.resolve())
                found[self.prefix_of(folder)] = folder
        return found

    @staticmethod
    def _within(root: Path, roots: Dict[str, Path]) -> List[Path]:
        """The other folders inside this one. A model belongs to the innermost."""
        base = root.resolve()
        others = [folder.resolve() for folder in roots.values()]
        return [
            root / other.relative_to(base)
            for other in others if other != base and other.is_relative_to(base)
        ]

    def find_model(self, model_id: str) -> Optional[Path]:
        """The file of a model, or None if there is no such model."""
        prefix, name = library.split_id(model_id)
        roots = self._roots()
        root = roots.get(prefix)
        path = library.resolve(root, name) if root else None
        if root is None or path is None:
            return None
        inner = [folder.resolve() for folder in self._within(root, roots)]
        return None if any(path.is_relative_to(folder) for folder in inner) else path

    def folder_of(self, model_id: str) -> Path:
        """The folder of models that a model is in."""
        return self._roots().get(library.split_id(model_id)[0]) or self.models_path()

    def list_models(
        self, hardware: HardwareInfo, chosen: Optional[Dict[str, "ModelSettings"]] = None
    ) -> List[Dict[str, Any]]:
        """Every model that can be used, with how it would run."""
        own = {model: one.how_to_run() for model, one in (chosen or {}).items()}
        roots = self._roots()
        found: List[Dict[str, Any]] = []
        for prefix, root in roots.items():
            try:
                found += library.list_models(
                    root, hardware, self.context, own, prefix,
                    # One part of an image model is a small chat model, but not for chats.
                    [*self._within(root, roots), root / image_models.FOLDER],
                )
            except OSError as error:
                # Such as a drive that was unplugged. The other folders still work.
                logger.warning("Couldn't look for models in {}: {}", root, error)
        return found

    def refuse_folder(self, folder: str) -> Optional[str]:
        """Why a folder can't be added to these settings, or None if it can."""
        path = Path(folder)
        if not path.is_dir():
            return f"{folder} doesn't exist. Make the folder first, or check the path."
        place = path.resolve()
        other = self.lm_studio_path()
        if other and place.is_relative_to(other.resolve()):
            return "The app uses the models from LM Studio already."
        for known in self.own_folders():
            if place.is_relative_to(known.resolve()):
                return f"The app looks in {known} already, and in the folders inside it."
        return None


class ModelSettings(BaseModel):
    """What the person chose for one model. Anything left out is decided for them."""

    model_config = ConfigDict(extra="forbid")

    context: Optional[int] = Field(None, ge=512, le=1_048_576)
    gpu_layers: Optional[int] = Field(None, ge=0, le=10_000)
    small_cache: Optional[bool] = None  # 8 bits for the conversation cache, not 16
    pictures: Optional[bool] = None  # False leaves out the part that sees them
    expert_cache: Optional[bool] = None  # Keeps the busiest experts on the graphics card
    # GB to leave free on the graphics card. Only counts while the app decides the layers.
    gpu_free: Optional[int] = Field(None, ge=1, le=64)
    guess_ahead: Optional[bool] = None  # A helper guesses words, and the model checks them
    temperature: Optional[float] = Field(None, ge=0, le=2)
    thinking: Optional[Literal["off", "brief", "long"]] = None
    max_tokens: Optional[int] = Field(None, ge=16, le=1_048_576)
    top_p: Optional[float] = Field(None, gt=0, le=1)
    top_k: Optional[int] = Field(None, ge=0, le=1000)
    min_p: Optional[float] = Field(None, ge=0, le=1)
    repeat_penalty: Optional[float] = Field(None, ge=0.5, le=2)
    seed: Optional[int] = Field(None, ge=0, le=2**32 - 2)
    stop: Optional[List[Annotated[str, Field(min_length=1, max_length=200)]]] = Field(
        None, max_length=8
    )

    def how_to_run(self) -> library.HowToRun:
        return library.HowToRun(
            self.context, self.gpu_layers, bool(self.small_cache), self.pictures is not False,
            self.gpu_free, bool(self.guess_ahead),
        )

    def with_style(self, style: "ReplyStyle") -> "ModelSettings":
        """These settings, with what was chosen for one chat in front of them."""
        return self.model_copy(update=style.model_dump(exclude_none=True))

    def for_reply(
        self, usual: AppSettings, recommended: Optional[Dict[str, float]] = None
    ) -> Dict[str, Any]:
        """
        What to ask llama.cpp for with each reply. It decides whatever is left out, and
        uses what the model's maker recommends in the file (`recommended`) where there is
        such a thing. So the usual settings are only for models that recommend nothing.
        """
        names = {
            "temperature", "top_p", "top_k", "min_p", "repeat_penalty", "max_tokens", "seed",
            "stop",
        }
        usually = {"temperature": usual.temperature, "top_p": usual.top_p}
        asked = {
            **{name: value for name, value in usually.items() if name not in (recommended or {})},
            **self.model_dump(include=names, exclude_none=True),
        }
        if self.thinking == "off":
            asked |= NO_THINKING
        elif self.thinking:
            asked |= {
                "thinking_budget_tokens": THINKING_TOKENS[self.thinking],
                "reasoning_budget_message": "\n\nThat is enough thinking. I will answer now.\n",
            }
        return asked


class Sampling(BaseModel):
    """How a model picks its words. What suits one model is wrong for the next."""

    model_config = ConfigDict(extra="forbid")

    temperature: Optional[float] = Field(None, ge=0, le=2)
    top_p: Optional[float] = Field(None, gt=0, le=1)
    top_k: Optional[int] = Field(None, ge=0, le=1000)
    min_p: Optional[float] = Field(None, ge=0, le=1)
    repeat_penalty: Optional[float] = Field(None, ge=0.5, le=2)


class ReplyStyle(Sampling):
    """How replies in one chat are written, whichever model writes them."""

    thinking: Optional[Literal["off", "brief", "long"]] = None
    max_tokens: Optional[int] = Field(None, ge=16, le=1_048_576)


class ChatStyle(ReplyStyle):
    """
    A chat's style as it is stored. How words are picked is remembered for each model that
    was used in the chat. The fields themselves are for any model: from saved instructions,
    or chosen before a model was loaded.
    """

    by_model: Optional[Dict[str, Sampling]] = None

    @model_validator(mode="before")
    @classmethod
    def _older(cls, value: Any) -> Any:
        """A chat once kept only the creativity for each model."""
        if isinstance(value, dict) and "temperatures" in value:
            value = dict(value)
            kept = value.pop("temperatures") or {}
            value.setdefault("by_model", {m: {"temperature": t} for m, t in kept.items()})
        return value

    def for_model(self, model: Optional[str]) -> ReplyStyle:
        """The style for replies that this model writes."""
        style = ReplyStyle(**self.model_dump(exclude={"by_model"}))
        own = (self.by_model or {}).get(model or "")
        return style.model_copy(update=own.model_dump(exclude_none=True)) if own else style

    def with_choice(self, style: ReplyStyle, model: Optional[str]) -> "ChatStyle":
        """This style after the person chose `style` while this model was loaded."""
        if not model:
            return self.model_copy(update=style.model_dump())
        others = {name: one for name, one in (self.by_model or {}).items() if name != model}
        for_any, own = {}, {}
        for name in Sampling.model_fields:
            chosen = getattr(style, name)
            # Without a choice, what is for any model would still apply. So that goes too.
            for_any[name] = None if chosen is None else getattr(self, name)
            if chosen != for_any[name]:
                own[name] = chosen
        if own:
            others[model] = Sampling(**own)
        return ChatStyle(
            **for_any, thinking=style.thinking, max_tokens=style.max_tokens,
            by_model=others or None,
        )


async def load_style(db: AsyncSession, chat_id: int) -> ChatStyle:
    row = await db.get(Setting, f"{_CHAT_PREFIX}{chat_id}")
    return ChatStyle.model_validate(row.value) if row else ChatStyle()


async def save_style(db: AsyncSession, chat_id: int, style: ReplyStyle) -> None:
    """Store a chat's style, without committing. Nothing is kept when nothing was chosen."""
    key = f"{_CHAT_PREFIX}{chat_id}"
    await db.execute(delete(Setting).where(Setting.key == key))
    if values := style.model_dump(exclude_none=True):
        db.add(Setting(key=key, value=values))


async def load_model_settings(db: AsyncSession, model_id: str) -> ModelSettings:
    row = await db.get(Setting, _MODEL_PREFIX + model_id)
    return ModelSettings.model_validate(row.value) if row else ModelSettings()


async def all_model_settings(db: AsyncSession) -> Dict[str, ModelSettings]:
    rows = await db.scalars(select(Setting).where(Setting.key.startswith(_MODEL_PREFIX)))
    return {
        row.key.removeprefix(_MODEL_PREFIX): ModelSettings.model_validate(row.value)
        for row in rows
    }


async def save_model_settings(db: AsyncSession, model_id: str, chosen: ModelSettings) -> None:
    """Store what was chosen for a model. Nothing is kept when that is nothing."""
    values = chosen.model_dump(exclude_none=True)
    row = await db.get(Setting, _MODEL_PREFIX + model_id)
    if row and values:
        row.value = values
    elif row:
        await db.delete(row)
    elif values:
        db.add(Setting(key=_MODEL_PREFIX + model_id, value=values))
    await db.commit()


async def load_workflow(db: AsyncSession) -> Optional[Dict[str, Any]]:
    """The ComfyUI workflow that the person took over, if any."""
    row = await db.get(Setting, _WORKFLOW_KEY)
    return row.value if row else None


async def save_workflow(db: AsyncSession, workflow: Optional[Dict[str, Any]]) -> None:
    await db.execute(delete(Setting).where(Setting.key == _WORKFLOW_KEY))
    if workflow is not None:
        db.add(Setting(key=_WORKFLOW_KEY, value=workflow))
    await db.commit()


async def load_settings(db: AsyncSession) -> AppSettings:
    row = await db.get(Setting, _SETTINGS_KEY)
    loaded = AppSettings.model_validate(row.value) if row else AppSettings()
    client.set_token(loaded.hf_token)
    return loaded


async def save_settings(db: AsyncSession, changes: Dict[str, Any]) -> AppSettings:
    """Validate and store changed settings, keeping the rest."""
    current = (await load_settings(db)).model_dump()
    updated = AppSettings.model_validate({**current, **changes})
    row = await db.get(Setting, _SETTINGS_KEY)
    if row:
        row.value = updated.model_dump()
    else:
        db.add(Setting(key=_SETTINGS_KEY, value=updated.model_dump()))
    await db.commit()
    client.set_token(updated.hf_token)
    return updated


class Services:
    """Holds the engine, the downloads and the detected hardware."""

    def __init__(self) -> None:
        self.engine = Engine()
        self.image_engine = ImageEngine()
        self.card = GraphicsCard()  # Take a turn before using or changing the loaded model
        self.image_note: Optional[str] = None  # What went wrong when the image app gave it back
        self._endings: Set["asyncio.Task[None]"] = set()
        self.downloads = DownloadManager(get_data_dir() / "downloads.json")
        self._hardware: Optional["asyncio.Task[HardwareInfo]"] = None

    async def hardware(self, refresh: bool = False) -> HardwareInfo:
        """
        The PC's hardware, including how much graphics memory other apps use. That is
        only measured while no model is loaded, so that a model never counts itself. An
        image app that has the card right now doesn't count either.
        """
        idle = self.engine.status in ("idle", "error")
        if (holder := self.card.holder) and holder.kind == "job" and not holder.is_ending:
            idle = False
        if self._hardware is None or (refresh and idle and self._hardware.done()):
            self._hardware = asyncio.create_task(asyncio.to_thread(get_hardware_info))
        return await asyncio.shield(self._hardware)

    async def usable_hardware(self) -> HardwareInfo:
        """The hardware that models can really run on, for every estimate of what fits."""
        hardware = await self.hardware()
        return replace(hardware, gpus=[]) if self.engine.gpu_unusable() else hardware

    async def image_hardware(self) -> HardwareInfo:
        """The same for the built-in image generator, whose engine is another one."""
        installed = await asyncio.to_thread(image_runtime.installed)
        if installed is None:
            return await self.usable_hardware()
        hardware = await self.hardware()
        return hardware if installed["devices"] else replace(hardware, gpus=[])

    async def unload_when_idle(self) -> None:
        """Free the memory of a model that hasn't been used for a while. Runs forever."""
        while True:
            await asyncio.sleep(IDLE_CHECK_SECONDS)
            try:
                async with async_session_maker() as db:
                    minutes = (await load_settings(db)).unload_after
                if self.card.holder or not minutes:
                    continue
                if self.engine.idle_seconds() > minutes * 60:
                    logger.info("Unloading {}, unused for a while", self.engine.model)
                    async with self.card.turn_for_change("Freeing memory"):
                        await self.engine.unload()
            except Exception:
                logger.exception("Couldn't check for an unused model")

    @asynccontextmanager
    async def lend_card(
        self, label: str, make_room: bool = True,
        release: Optional[Callable[[], Awaitable[Any]]] = None,
    ) -> AsyncIterator[Turn]:
        """
        Give the graphics card to something other than the chat model, such as a program that
        makes pictures. It waits until nobody uses the model, and unloads it. Afterwards, also
        after an error, `release` must free the memory that was taken, and then the chat model
        is loaded again. That happens in the background, so that the result can be shown
        before it. Do all the work in one go, because every switch takes time. `label` says
        in the interface what is happening. With `make_room` off, the chat model stays loaded.
        """
        turn = await self.card.take("job", label)
        before: Optional[Tuple[Optional[str], Optional[int]]] = None
        started = False
        try:
            if make_room and self.engine.state()["status"] == "ready":
                before = (self.engine.model, self.engine.context)
                await self._make_room()
            started = True
            yield turn
        finally:
            turn.is_ending = True
            ending = asyncio.create_task(
                self._take_back(turn, before, release if started else None)
            )
            self._endings.add(ending)
            ending.add_done_callback(self._endings.discard)

    async def _take_back(
        self, turn: Turn, before: Optional[Tuple[Optional[str], Optional[int]]],
        release: Optional[Callable[[], Awaitable[Any]]],
    ) -> None:
        try:
            if release:
                try:
                    await release()
                except Exception:
                    logger.exception("Couldn't free the graphics card after: {}", turn.label)
            # Whatever model the person waits with, such as one they just chose, would only
            # replace it again.
            if before and not self.card.is_model_wanted():
                turn.label = "Loading the chat model again"
                await self._bring_back(*before)
        finally:
            turn.release()

    async def _make_room(self) -> None:
        """Unload the model, and wait until the graphics card really has the memory back."""
        taken = (self.engine.memory or {}).get("gpu", 0)
        free = await self._free_on_card() if taken else None
        await self.engine.unload()
        if free is None:
            return
        deadline = time.monotonic() + MAKE_ROOM_SECONDS
        # Not all of it, because other programs use the card too.
        while (now := await self._free_on_card()) is not None and now < free + taken * 0.7:
            if time.monotonic() > deadline:
                raise EngineError(
                    "The graphics card didn't get its memory back from the chat model. "
                    "Close other programs that use it, and try again."
                )
            await asyncio.sleep(0.5)

    @staticmethod
    async def _free_on_card() -> Optional[int]:
        gpus = (await asyncio.to_thread(get_hardware_info)).gpus
        free = [gpu.vram_free for gpu in gpus if gpu.vram_free is not None]
        return sum(free) if free else None

    async def _bring_back(self, model: Optional[str], context: Optional[int]) -> None:
        from api.routes import models  # It needs this module, so not at the top

        try:
            async with async_session_maker() as db:
                await models.load(self, db, model or "", context, force=True)
        except Exception as error:
            # The person can still load it, and the next message tries again too.
            logger.warning("Couldn't load {} again: {}", model, error)

    async def shutdown(self) -> None:
        for ending in self._endings:
            ending.cancel()
        await self.image_engine.shutdown()
        await self.downloads.shutdown()
        await self.engine.unload()


services = Services()


def get_services() -> Services:
    """FastAPI dependency, so tests can replace the services."""
    return services
