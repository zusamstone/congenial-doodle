"""Routes for the models on this PC."""
import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

import library
from database.db import get_db
from engine.runtime import EngineError
from services import Services, get_services, load_settings

router = APIRouter()


class LoadRequest(BaseModel):
    model: str
    context: Optional[int] = Field(None, ge=512, le=1_048_576)


@router.get("/")
async def list_models(
    services: Services = Depends(get_services), db: AsyncSession = Depends(get_db)
) -> List[Dict[str, Any]]:
    """List the models in the models folder."""
    root = (await load_settings(db)).models_path()
    return await asyncio.to_thread(library.list_models, root, await services.hardware())


@router.post("/load")
async def load_model(
    request: LoadRequest,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Load a model. The first load also installs the engine."""
    settings = await load_settings(db)
    path = library.resolve(settings.models_path(), request.model)
    if path is None:
        raise HTTPException(404, "That model isn't in your models folder.")
    try:
        await services.engine.load(
            request.model, path, await services.hardware(), request.context or settings.context
        )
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
