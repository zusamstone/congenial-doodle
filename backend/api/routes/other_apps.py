"""
The models for other programs on this PC, in the form that most AI programs know from
OpenAI. It is off until the person turns it on, and `OnlyLocal` in main.py keeps other
PCs and websites out.
"""
import asyncio
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

import library
from api.routes import models
from api.routes.chat import ClosingStream
from database.db import get_db
from engine.runtime import EngineError
from services import Services, get_services, load_settings

router = APIRouter()

OFF = "Turn on \"Let other apps use your models\" in Congenial Doodle's settings first."


def _refuse(status: int, message: str) -> JSONResponse:
    """An error in OpenAI's form, which other programs show to the person."""
    return JSONResponse({"error": {"message": message, "type": "invalid_request_error"}}, status)


async def _models(services: Services, db: AsyncSession) -> List[str]:
    settings = await load_settings(db)
    found = await asyncio.to_thread(
        library.list_models, settings.models_path(), await services.usable_hardware()
    )
    return [model["id"] for model in found]


def _match(name: Any, ids: List[str]) -> Optional[str]:
    """The model that a program names, by its id or its file name. None if there is none."""
    if not isinstance(name, str):
        return None
    wanted = name.lower().removesuffix(".gguf")
    for model in ids:
        known = model.lower().removesuffix(".gguf")
        if wanted in (known, known.rsplit("/", 1)[-1]):
            return model
    return None


@router.get("/models")
async def list_models(
    db: AsyncSession = Depends(get_db), services: Services = Depends(get_services)
) -> Any:
    if not (await load_settings(db)).other_apps:
        return _refuse(403, OFF)
    data: List[Dict[str, Any]] = [
        {"id": model, "object": "model", "created": 0, "owned_by": "local"}
        for model in await _models(services, db)
    ]
    return {"object": "list", "data": data}


@router.post("/chat/completions")
async def chat_completions(
    request: Request,
    db: AsyncSession = Depends(get_db),
    services: Services = Depends(get_services),
) -> Response:
    """
    Answer with the model that the program names, and load it if needed. A name that
    isn't one of the models gets the loaded one, or the last one that was.
    """
    if not (await load_settings(db)).other_apps:
        return _refuse(403, OFF)
    body = await request.body()
    try:
        named = json.loads(body).get("model")
    except (ValueError, AttributeError):
        return _refuse(400, "The request isn't valid JSON.")
    engine = services.engine
    ready = engine.state()["status"] == "ready"
    wanted = _match(named, await _models(services, db)) or (
        engine.model if ready else engine.last_model
    )
    try:
        if wanted and not (ready and engine.model == wanted):
            if engine.is_replying():
                return _refuse(503, "Another model is writing a reply. Try again after that.")
            await models.load(services, db, wanted)
        # A long answer shouldn't keep the database waiting.
        await db.close()
        status, kind, content = await engine.forward(body)
    except HTTPException as error:
        return _refuse(503, str(error.detail))
    except EngineError as error:
        return _refuse(503, str(error))
    return ClosingStream(content, status_code=status, media_type=kind)
