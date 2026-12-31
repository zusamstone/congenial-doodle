"""
The built-in image generator: makes pictures without another app.

It starts stable-diffusion.cpp's `sd-cli` for one picture and lets it end, in place of
keeping its server open. The graphics card is then free again for certain, there is no port
that other programs could reach, and Stop only has to end a program.
"""
import asyncio
import random
import re
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncGenerator, Dict, List, Optional, Union

import psutil
from loguru import logger

import image_apps
import image_models
from engine import image_runtime
from engine.runtime import EngineError
from hub import fit
from image_apps import ImageApp, ImageAppError, ImageSettings, NothingChosen, Recipe
from image_models import ImageModel, OwnModel
from image_prompts import Reads
from utils.hardware_detection import free_graphics_memory
from utils.portable_paths import get_image_engine_dir, get_logs_dir

if TYPE_CHECKING:
    from services import AppSettings, Services

# What it prints after every step. Loading files looks the same but with # in the bar.
_STEP = re.compile(r"\|[=> ]*\| (\d+)/(\d+) - ")
# This asks the engine to open a file, which words from a chat must not do.
_FILE_IN_PROMPT = re.compile(r"<lora:[^>]*>", re.IGNORECASE)
# A picture of 1024 by 1024 can take half an hour without a graphics card. The newer models
# also draw well at this size, the others don't.
PROCESSOR_SIDE = 512
_LOG_END = 200_000


def log_path() -> Path:
    return get_logs_dir() / "image-engine.log"


def steps_done(log: str, steps: int) -> float:
    """How much of the drawing is done, from 0 to 1, by what the engine printed."""
    # The same bar counts the tiles of a big picture at the end.
    done = [int(at) for at, total in _STEP.findall(log) if int(total) == steps]
    return max(done, default=0) / steps


def why_failed(log: str) -> str:
    """Turn the engine's log into a sentence."""
    lowered = log.lower()
    if any(text in lowered for text in ("out of memory", "failed to allocate", "bad_alloc")):
        return (
            "There isn't enough memory for this picture. Try a smaller size or a smaller image "
            "model."
        )
    if "vk::devicelost" in lowered or "device lost" in lowered:
        return "The graphics card's driver stopped. Updating the driver often fixes this."
    return f"The picture couldn't be made. Details are in {log_path()}."


class BuiltIn(ImageApp):
    """One picture, made by the engine that comes with the app."""

    name = "Congenial Doodle"

    def __init__(self, services: "Services", settings: "AppSettings") -> None:
        # No address, so nothing of the other apps' way to talk is set up here.
        self._services = services
        self._engine = services.image_engine
        self._places = settings.image_folders()
        self._job: Optional[Path] = None

    async def close(self) -> None:
        """Nothing stays open."""

    def chosen(self, settings: ImageSettings) -> Optional[Union[ImageModel, OwnModel]]:
        """The model that the person chose, or else the first one that is there."""
        there: List[Union[ImageModel, OwnModel]] = [
            model for model in image_models.CATALOG
            if not image_models.missing(model, self._places)
        ]
        wanted = next((one for one in there if one.id == settings.built_in_model), None)
        if wanted or not settings.built_in_model.startswith(image_models.OWN):
            if found := wanted or next(iter(there), None):
                return found
        own = image_models.find_own(settings.built_in_model, self._places)
        if own and not own.problem:
            return own
        there += [one for one in image_models.own_models(self._places) if not one.problem]
        return next(iter(there), None)

    async def _model(self, settings: ImageSettings) -> Union[ImageModel, OwnModel]:
        model = await asyncio.to_thread(self.chosen, settings)
        if model is None:
            raise NothingChosen("Download an image model in Settings first.")
        return model

    async def models(self) -> List[str]:
        return []  # The interface has a list of its own for these

    async def with_model(self, settings: ImageSettings) -> ImageSettings:
        return settings.model_copy(update={"model": (await self._model(settings)).name})

    async def _about(self, model: str, folder: str = "") -> Dict[str, Any]:
        own = await asyncio.to_thread(image_models.own_models, self._places)
        return next((one.about for one in own if one.name == model), {})

    async def reads(self, settings: ImageSettings, workflow: Optional[Dict[str, Any]]) -> Reads:
        model = await self._model(settings)
        if isinstance(model, ImageModel):
            chosen = settings.kinds.get(model.name)
            return Reads(model=model.name, kind=chosen or model.kind, sure=True)
        return await super().reads(settings, None)

    async def recipe(self, settings: ImageSettings) -> Recipe:
        model = await self._model(settings)
        if not isinstance(model, ImageModel):
            return await super().recipe(settings)
        side = model.side
        if model.kind == "sentences" and not fit.gpu_budget(await self._services.image_hardware()):
            side = min(side, PROCESSOR_SIDE)
        return Recipe(
            width=settings.width or side, height=settings.height or side,
            steps=settings.steps or model.steps,
            guidance=model.guidance if settings.guidance is None else settings.guidance,
        )

    async def estimate(self, settings: ImageSettings) -> Optional[fit.Estimate]:
        hardware = await self._services.image_hardware()
        return fit.estimate_picture((await self._model(settings)).needs(), hardware)

    async def set_up(self) -> AsyncGenerator[Optional[float], None]:
        """Download the engine if this version of the app hasn't got it yet."""
        if await asyncio.to_thread(image_runtime.installed):
            return
        setup = asyncio.create_task(self._engine.prepare(await self._services.hardware()))
        try:
            while not setup.done():
                state = self._engine
                yield state.received / state.total if state.total else None
                await asyncio.wait([setup], timeout=image_apps.CHECK_EVERY)
            await setup
        except EngineError as error:
            raise ImageAppError(str(error)) from error
        finally:
            setup.cancel()

    async def make(
        self, prompt: str, avoid: str, settings: ImageSettings,
        workflow: Optional[Dict[str, Any]],
    ) -> AsyncGenerator[Dict[str, Any], None]:
        model = await self._model(settings)
        recipe = await self.recipe(settings)
        engine = await asyncio.to_thread(image_runtime.installed)
        if engine is None:
            raise ImageAppError("The image engine isn't set up. Try again.")
        self._job = job = Path(tempfile.mkdtemp(prefix="job-", dir=get_image_engine_dir()))
        # In files, because every program on the PC can see what is in a command.
        (job / "prompt.txt").write_bytes(_FILE_IN_PROMPT.sub("", prompt).encode("utf-8"))
        command = [
            engine["program"],
            *(image_models.options_for(model, self._places) if isinstance(model, ImageModel)
              else ["--model", str(model.path)]),
            "--prompt-file", str(job / "prompt.txt"),
            "--width", str(recipe.width), "--height", str(recipe.height),
            "--steps", str(recipe.steps), "--cfg-scale", str(recipe.guidance),
            "--seed", str(random.randrange(2**31)), "--output", str(job / "picture.png"),
            # It would put the folders of this PC into a picture that people pass on.
            "--disable-image-metadata",
        ]
        if fit.paints_in_tiles(recipe.width, recipe.height, await self._free_memory()):
            command += ["--vae-tiling", "--vae-tile-size", f"{fit.TILE_SIDE}x{fit.TILE_SIDE}"]
        if avoid and recipe.guidance > 1:  # Without guidance it has no effect
            (job / "avoid.txt").write_bytes(_FILE_IN_PROMPT.sub("", avoid).encode("utf-8"))
            command += ["--negative-prompt-file", str(job / "avoid.txt")]
        try:
            process = await self._engine.start(command, log_path())
        except EngineError as error:
            raise ImageAppError(str(error)) from error
        yield {"progress": None}
        while process.poll() is None:
            await asyncio.sleep(image_apps.CHECK_EVERY)
            yield {"progress": steps_done(await self._log(), recipe.steps) or None}
        picture = job / "picture.png"
        if process.returncode or not picture.is_file():
            logger.error("The image engine ended with {}", process.returncode)
            raise ImageAppError(why_failed(await self._log()))
        yield {"picture": image_apps._picture(await asyncio.to_thread(picture.read_bytes))}

    async def _free_memory(self) -> int:
        """What is free where the picture gets made, now that the chat model has left."""
        hardware = await self._services.image_hardware()
        if not fit.gpu_budget(hardware):
            return (await asyncio.to_thread(psutil.virtual_memory)).available
        free = await asyncio.to_thread(free_graphics_memory)
        return fit.gpu_budget(hardware) if free is None else free

    @staticmethod
    async def _log() -> str:
        def read() -> str:
            with log_path().open("rb") as handle:
                handle.seek(0, 2)
                handle.seek(max(0, handle.tell() - _LOG_END))
                return handle.read().decode("utf-8", errors="replace")

        try:
            return await asyncio.to_thread(read)
        except OSError:
            return ""

    async def release(self, free: bool) -> Optional[str]:
        """End the program, if it still runs. That always frees the card."""
        await self._engine.stop()
        job, self._job = self._job, None
        if job:
            await asyncio.to_thread(shutil.rmtree, job, True)
        return None


async def open_app(services: "Services", settings: "AppSettings") -> ImageApp:
    """What makes the pictures: the built-in generator, or the app that the person chose."""
    images = settings.images
    if images.uses_built_in():
        app = BuiltIn(services, settings)
        await app._model(images)
        return app
    if not images.url:
        raise NothingChosen("Enter the address of your image app in Settings first.")
    return await image_apps.connect(images.url)
