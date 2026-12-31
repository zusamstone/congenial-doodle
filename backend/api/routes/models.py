"""Routes for the models on this PC."""
import asyncio
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil
from fastapi import APIRouter, Depends, HTTPException, Request
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

import library
import lm_studio
from database.db import get_db
from engine import outside
from engine.runtime import EngineError
from hub import fit, gguf
from services import (
    AppSettings,
    ModelSettings,
    Services,
    all_model_settings,
    get_services,
    load_model_settings,
    load_settings,
    save_model_settings,
)

router = APIRouter()


class LoadRequest(BaseModel):
    model: str
    context: Optional[int] = Field(None, ge=512, le=1_048_576)
    force: bool = False  # Load it even if it doesn't seem to fit


def _find(settings: AppSettings, model_id: str) -> Path:
    path = settings.find_model(model_id)
    if path is None:
        raise HTTPException(404, "That model isn't in your models folders.")
    return path


def _outside_place(settings: AppSettings, model_id: str) -> outside.Place:
    """The engine outside the app that has this model. 409 when it isn't in use any more."""
    place = settings.outside_place()
    if place is None:
        raise HTTPException(
            409, "This model runs in another engine, which is turned off under Settings, Engines."
        )
    return place


async def outside_models(settings: AppSettings) -> List[Dict[str, Any]]:
    """The models of the engine that the person runs themselves. None while it is off."""
    place = settings.outside_place()
    if place is None:
        return []
    try:
        names = await outside.models(place)
    except EngineError as error:
        logger.info("No models from {}: {}", place.name, error)
        return []
    unknown = fit.Estimate(fit.UNKNOWN).to_dict()
    return [
        {
            "id": outside.PREFIX + name, "name": name, "quant": fit.quant_of(name), "size": 0,
            "params": fit.params_from_name(name), "pictures": False, "outside": place.name,
            **unknown,
        }
        for name in names
    ]


def _gb(size: int) -> str:
    return f"{size / fit.GIB:.1f} GB"


def memory_available() -> int:
    return psutil.virtual_memory().available


def memory_warning(estimate: fit.Estimate, ram_available: int) -> Optional[str]:
    """Say why loading a model now could slow the PC to a crawl, if it could."""
    if estimate.over_gpu:
        return (
            f"This puts about {_gb(estimate.gpu_memory)} on your graphics card, which is more "
            "than it has free. The model may not load, or replies can be very slow. Put fewer "
            "layers on the card, or let the app choose."
        )
    if estimate.fit == fit.TOO_BIG:
        needed = _gb(estimate.gpu_memory + estimate.ram_memory)
        return (
            f"This model needs about {needed} of memory, which is more than this PC can "
            "give it. Loading it can make the PC very slow. A smaller version, a "
            "smaller model or a shorter context length is a better choice."
        )
    if estimate.ram_memory > ram_available:
        return (
            f"This model needs about {_gb(estimate.ram_memory)} of system memory, and only "
            f"{_gb(ram_available)} is free right now. Close some apps first, or replies "
            "can be very slow."
        )
    return None


async def _estimate(
    services: Services, root: Path, path: Path, context: int, chosen: ModelSettings
) -> tuple[fit.Estimate, Optional[str], Optional[gguf.Shape]]:
    """How a model would run with these settings, and a warning if that is a bad idea."""
    try:
        size = await asyncio.to_thread(
            library.size_of, path, chosen.pictures is not False, root
        )
    except OSError as error:
        raise HTTPException(404, "Part of this model is missing. Download it again.") from error
    shape = await asyncio.to_thread(gguf.shape_of_file, path)
    estimate = library.estimate(
        path, size, await services.usable_hardware(), context, chosen.gpu_layers, shape,
        bool(chosen.small_cache),
    )
    # The model that is loaded now makes room first.
    free = memory_available() + services.engine.ram_in_use()
    return estimate, memory_warning(estimate, free), shape


async def _refuse_if_too_big(
    services: Services, root: Path, path: Path, context: int, chosen: ModelSettings
) -> None:
    _, warning, _ = await _estimate(services, root, path, context, chosen)
    if warning:
        raise HTTPException(409, warning)


async def _describe(
    services: Services, db: AsyncSession, model_id: str, chosen: ModelSettings
) -> Dict[str, Any]:
    """Everything the settings panel shows for these choices."""
    settings = await load_settings(db)
    if model_id.startswith(outside.PREFIX):
        kind = _outside_place(settings, model_id).known
        return {
            "path": None, "chosen": chosen.model_dump(),
            "defaults": settings.model_dump(include={"context", "temperature", "top_p"}),
            "recommended": {}, "chat_format": None,
            "estimate": fit.Estimate(fit.UNKNOWN).to_dict(), "warning": None, "layers": None,
            "sees_pictures": False, "has_experts": False, "max_context": None,
            # The engine that runs it, and the settings here that it doesn't obey.
            "outside": kind.name,
            "ignored": kind.describe()["ignores"] + [
                "gpu_layers", "small_cache", "pictures", "expert_cache"
            ],
        }
    root = settings.folder_of(model_id)
    path = _find(settings, model_id)
    estimate, warning, shape = await _estimate(
        services, root, path, chosen.context or settings.context, chosen
    )
    hardware = await services.usable_hardware()
    facts = await asyncio.to_thread(gguf.facts_of_file, path)
    usual = settings.model_dump(include={"context", "temperature", "top_p"})
    usual["context"] = fit.usable_context(settings.context, shape)
    return {
        "path": str(path),
        "chosen": chosen.model_dump(),
        # What applies where the person chose nothing. The maker's advice comes first.
        "defaults": {**usual, **{n: v for n, v in facts.recommended.items() if n in usual}},
        "recommended": facts.recommended,
        # False when the file doesn't say how to format a chat. None when it can't be read.
        "chat_format": facts.has_chat_format,
        "estimate": estimate.to_dict(),
        "warning": warning,
        # Without a graphics card, or for a file it can't read, there is nothing to split.
        "layers": shape.layers if shape and hardware.used_gpus else None,
        "sees_pictures": library.projector_of(path, root) is not None,
        # Only a model with experts can keep some of them on the card.
        "has_experts": bool(shape and shape.expert_params and hardware.used_gpus),
        "max_context": shape.trained_context if shape else None,
    }


@router.get("/settings")
async def get_model_settings(
    model: str,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """A model's settings, and the memory it needs with them."""
    return await _describe(services, db, model, await load_model_settings(db, model))


@router.post("/settings/preview")
async def preview_model_settings(
    model: str,
    chosen: ModelSettings,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """The memory a model would need with other settings. This changes nothing."""
    return await _describe(services, db, model, chosen)


@router.put("/settings")
async def put_model_settings(
    model: str,
    chosen: ModelSettings,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Save a model's settings. Those about memory apply the next time it loads."""
    described = await _describe(services, db, model, chosen)
    await save_model_settings(db, model, chosen)
    return described


@router.get("/")
async def list_models(
    services: Services = Depends(get_services), db: AsyncSession = Depends(get_db)
) -> List[Dict[str, Any]]:
    """List the models on this PC."""
    settings = await load_settings(db)
    own = await asyncio.to_thread(
        settings.list_models, await services.usable_hardware(), await all_model_settings(db)
    )
    return own + await outside_models(settings)


async def load(
    services: Services, db: AsyncSession, model_id: str,
    context: Optional[int] = None, force: bool = False,
) -> None:
    """
    Load a model with its own settings, unless it is a bad idea and not forced. Only for
    whoever has a turn from `services.card`.
    """
    settings = await load_settings(db)
    chosen = await load_model_settings(db, model_id)
    if model_id.startswith(outside.PREFIX):
        # That engine loads it itself, with the first reply. Nothing here can be too big.
        place = _outside_place(settings, model_id)
        try:
            await services.engine.use_outside(
                model_id, place, context or chosen.context or settings.context
            )
        except EngineError as error:
            raise HTTPException(502, str(error)) from error
        return
    root = settings.folder_of(model_id)
    path = _find(settings, model_id)
    shape = await asyncio.to_thread(gguf.shape_of_file, path)
    context = fit.usable_context(context or chosen.context or settings.context, shape)
    how = (context, chosen.gpu_layers, bool(chosen.small_cache))
    expert_cache = bool(chosen.expert_cache)
    try:
        if not force and not services.engine.has_loaded(model_id, *how, expert_cache):
            await _refuse_if_too_big(services, root, path, context, chosen)
            before = services.engine.gpu_unusable()
            await services.engine.prepare(await services.hardware())
            if services.engine.gpu_unusable() != before:
                # The model runs somewhere else than the first answer was about.
                await _refuse_if_too_big(services, root, path, context, chosen)
        await services.engine.load(
            model_id, path, await services.hardware(), *how, chosen.pictures is not False,
            expert_cache,
        )
    except EngineError as error:
        raise HTTPException(502, str(error)) from error


@router.post("/load")
async def load_model(
    request: LoadRequest,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """
    Load a model. The first load also installs the engine. If the model doesn't seem to
    fit, this answers 409 with the reason, and `force` loads it anyway.
    """
    try:
        async with services.card.turn_for_change("Loading a model"):
            await load(services, db, request.model, request.context, request.force)
    except EngineError as error:
        raise HTTPException(502, str(error)) from error
    return services.engine.state()


@router.post("/unload")
async def unload_model(services: Services = Depends(get_services)) -> Dict[str, Any]:
    """Unload the model and free its memory."""
    try:
        async with services.card.turn_for_change("Unloading a model"):
            await services.engine.unload()
    except EngineError as error:
        raise HTTPException(502, str(error)) from error
    return services.engine.state()


@router.post("/add", status_code=201)
async def add_model_file(
    name: str, model: str, request: Request, db: AsyncSession = Depends(get_db)
) -> Dict[str, str]:
    """Copy a .gguf file, sent as the request's body, into the folder for new models."""
    settings = await load_settings(db)
    root = settings.download_path()
    try:
        target = library.place_for(root, name, model)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if target.exists():
        raise HTTPException(409, f"{target.name} is in your models already.")
    part = target.with_name(target.name + ".part")
    size = int(request.headers.get("content-length") or 0)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(target.parent).free
        if size > free - fit.GIB:
            raise HTTPException(
                409, f"Not enough disk space: this needs {_gb(size)} and {_gb(free)} is free."
            )
        with await asyncio.to_thread(part.open, "wb") as file:
            async for chunk in request.stream():
                if file.tell() == 0 and chunk and not chunk.startswith(b"GGUF"):
                    raise HTTPException(422, f"{target.name} isn't a model file.")
                await asyncio.to_thread(file.write, chunk)
            written = file.tell()
        if written == 0 or (size and written != size):
            raise HTTPException(422, f"{target.name} arrived incomplete. Try again.")
        await asyncio.to_thread(part.replace, target)
    except OSError as error:
        raise HTTPException(409, f"Couldn't store the file: {error.strerror}") from error
    finally:
        # Also when the person cancels, which ends the stream with an error.
        part.unlink(missing_ok=True)
        if target.parent.is_dir() and not any(target.parent.iterdir()):
            target.parent.rmdir()
    return {"id": settings.prefix_of(root) + target.relative_to(root).as_posix()}


@router.delete("/{model_id:path}", status_code=204)
async def delete_model(
    model_id: str,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a model's files from the PC."""
    if model_id.startswith(lm_studio.PREFIX):
        raise HTTPException(409, "This model belongs to LM Studio. Delete it there.")
    settings = await load_settings(db)
    root = settings.folder_of(model_id)
    path = _find(settings, model_id)
    try:
        if services.engine.model == model_id:
            async with services.card.turn_for_change("Unloading a model"):
                if services.engine.model == model_id:
                    await services.engine.unload()
    except EngineError as error:
        raise HTTPException(409, str(error)) from error
    try:
        await asyncio.to_thread(library.delete, root, path)
    except OSError as error:
        raise HTTPException(409, f"Couldn't delete the model: {error.strerror}") from error
    await save_model_settings(db, model_id, ModelSettings())
