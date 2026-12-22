"""Routes for the models on this PC."""
import asyncio
from typing import Any, Dict, List, Optional

import psutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

import library
from database.db import get_db
from engine.runtime import EngineError
from hub import fit
from services import Services, get_services, load_settings

router = APIRouter()


class LoadRequest(BaseModel):
    model: str
    context: Optional[int] = Field(None, ge=512, le=1_048_576)
    force: bool = False  # Load it even if it doesn't seem to fit


def _gb(size: int) -> str:
    return f"{size / fit.GIB:.1f} GB"


def memory_warning(estimate: fit.Estimate, ram_available: int) -> Optional[str]:
    """Say why loading a model now could slow the PC to a crawl, if it could."""
    if estimate.fit == fit.TOO_BIG:
        needed = _gb(estimate.gpu_memory + estimate.ram_memory)
        return (
            f"This model needs about {needed} of memory, which is more than this PC can "
            "give it. Loading it can make the PC very slow. A smaller version or model "
            "is a better choice."
        )
    if estimate.ram_memory > ram_available:
        return (
            f"This model needs about {_gb(estimate.ram_memory)} of system memory, and only "
            f"{_gb(ram_available)} is free right now. Close some apps first, or replies "
            "can be very slow."
        )
    return None


@router.get("/")
async def list_models(
    services: Services = Depends(get_services), db: AsyncSession = Depends(get_db)
) -> List[Dict[str, Any]]:
    """List the models in the models folder."""
    settings = await load_settings(db)
    return await asyncio.to_thread(
        library.list_models, settings.models_path(), await services.hardware(), settings.context
    )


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
    settings = await load_settings(db)
    path = library.resolve(settings.models_path(), request.model)
    if path is None:
        raise HTTPException(404, "That model isn't in your models folder.")
    context = request.context or settings.context
    hardware = await services.hardware()
    if not request.force and services.engine.model != request.model:
        try:
            size = await asyncio.to_thread(library.size_of, path)
        except OSError as error:
            raise HTTPException(404, "Part of this model is missing. Download it again.") from error
        estimate = await asyncio.to_thread(library.estimate, path, size, hardware, context)
        # The model that is loaded now makes room first.
        free = psutil.virtual_memory().available + services.engine.ram_in_use()
        if warning := memory_warning(estimate, free):
            raise HTTPException(409, warning)
    try:
        await services.engine.load(request.model, path, hardware, context)
    except EngineError as error:
        raise HTTPException(502, str(error)) from error
    return services.engine.state()


@router.post("/unload")
async def unload_model(services: Services = Depends(get_services)) -> Dict[str, Any]:
    """Unload the model and free its memory."""
    await services.engine.unload()
    return services.engine.state()


@router.delete("/{model_id:path}", status_code=204)
async def delete_model(
    model_id: str,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a model's files from the PC."""
    root = (await load_settings(db)).models_path()
    path = library.resolve(root, model_id)
    if path is None:
        raise HTTPException(404, "That model isn't in your models folder.")
    if services.engine.model == model_id:
        await services.engine.unload()
    try:
        await asyncio.to_thread(library.delete, root, path)
    except OSError as error:
        raise HTTPException(409, f"Couldn't delete the model: {error.strerror}") from error
