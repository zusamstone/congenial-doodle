"""
The loaded model for other programs on this PC, in the form that most AI programs know
from OpenAI. It is off until the person turns it on, and `OnlyLocal` in main.py keeps
other PCs and websites out.
"""
from typing import Any, Dict

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from database.db import get_db
from engine.runtime import EngineError
from services import Services, get_services, load_settings

router = APIRouter()


def _refuse(status: int, message: str) -> JSONResponse:
    """An error in OpenAI's form, which other programs show to the person."""
    return JSONResponse({"error": {"message": message, "type": "invalid_request_error"}}, status)


async def _is_on(db: AsyncSession) -> bool:
    return (await load_settings(db)).other_apps


OFF = "Turn on \"Let other apps use the loaded model\" in Congenial Doodle's settings first."


@router.get("/models")
async def list_models(
    db: AsyncSession = Depends(get_db), services: Services = Depends(get_services)
) -> Any:
    """The loaded model, or nothing when there is none."""
    if not await _is_on(db):
        return _refuse(403, OFF)
    state = services.engine.state()
    loaded = [state["model"]] if state["status"] == "ready" else []
    models: list[Dict[str, Any]] = [
        {"id": model, "object": "model", "created": 0, "owned_by": "local"} for model in loaded
    ]
    return {"object": "list", "data": models}


@router.post("/chat/completions")
async def chat_completions(
    request: Request,
    db: AsyncSession = Depends(get_db),
    services: Services = Depends(get_services),
) -> Response:
    """Answer with the loaded model, whichever model the program names."""
    if not await _is_on(db):
        return _refuse(403, OFF)
    # A long answer shouldn't keep the database waiting.
    await db.close()
    try:
        status, kind, content = await services.engine.forward(await request.body())
    except EngineError as error:
        return _refuse(503, str(error))
    return StreamingResponse(content, status_code=status, media_type=kind)
