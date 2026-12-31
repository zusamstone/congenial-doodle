"""
The models for other programs on this PC, in the form that most AI programs know from
OpenAI. It is off until the person turns it on, and `OnlyLocal` in main.py keeps other
PCs and websites out.
"""
import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from api.routes import models
from api.routes.chat import ClosingStream
from card import Gone, Stopped, Turn, unless_gone
from database.db import get_db
from engine.runtime import EngineError
from other_app_requests import MAX_BYTES, BadRequest, for_engine, read
from server_log import app_name, waiting
from services import Services, get_services, load_settings

router = APIRouter()

OFF = "Start the server first, on the page Local server in Congenial Doodle."


def _refuse(status: int, message: str) -> JSONResponse:
    """An error in OpenAI's form, which other programs show to the person."""
    return JSONResponse({"error": {"message": message, "type": "invalid_request_error"}}, status)


async def _models(services: Services, db: AsyncSession) -> List[str]:
    settings = await load_settings(db)
    found = await asyncio.to_thread(
        settings.list_models, await services.usable_hardware()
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
    isn't one of the models gets the loaded one, or the last one that was. A chat in the app
    goes first, and keeps its model: a program that needs another one waits until the person
    has stopped chatting for a while.
    """
    if not (await load_settings(db)).other_apps:
        return _refuse(403, OFF)
    received = bytearray()
    async for piece in request.stream():
        received += piece
        if len(received) > MAX_BYTES:
            return _refuse(413, "The request is too large. 50 MB is the most.")
    try:
        asked = read(bytes(received))
    except BadRequest as error:
        return _refuse(400, str(error))
    engine = services.engine
    named = _match(asked.get("model"), await _models(services, db))
    # Waiting and a long answer shouldn't keep the database busy.
    await db.close()

    def replaces() -> bool:
        return bool(named) and engine.state()["status"] == "ready" and engine.model != named

    try:
        name = app_name(request.headers)
        with waiting(request.scope):
            turn = await unless_gone(
                request, services.card.take("app", name, model=named, replaces_model=replaces)
            )
    except Gone:
        return Response(status_code=204)
    try:
        return await unless_gone(request, turn.run(_answer(asked, named, services, db, turn)))
    except Gone:
        await turn.end()
        return Response(status_code=204)
    except HTTPException as error:
        await turn.end()
        return _refuse(503, str(error.detail))
    except Stopped as error:
        await turn.end()
        # Many programs try again by themselves after a 503, and the person wanted it to end.
        return _refuse(403, str(error))
    except EngineError as error:
        await turn.end()
        return _refuse(503, str(error))
    except BaseException:
        turn.release()
        raise


async def _answer(
    asked: Dict[str, Any], named: Optional[str], services: Services, db: AsyncSession, turn: Turn
) -> Response:
    engine = services.engine
    ready = engine.state()["status"] == "ready"
    wanted = named or (engine.model if ready else engine.last_model)
    if wanted and not (ready and engine.model == wanted):
        await models.load(services, db, wanted)
        await db.close()
    status, kind, content = await engine.forward(for_engine(asked, engine.context))
    first = await anext(content, b"")
    return ClosingStream(turn.stream(first, content), turn.end, status_code=status, media_type=kind)
