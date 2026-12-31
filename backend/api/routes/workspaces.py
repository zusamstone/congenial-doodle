"""The folder that a model may work in, and the changes that wait for the person."""
import asyncio
import json
from contextlib import aclosing
from typing import Any, AsyncGenerator, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from api.routes.chat import ClosingStream, take_turn
from database.db import async_session_maker, get_db
from database.models import Chat, FileChange, Setting, utcnow
from engine.runtime import EngineError
from hub import gguf
from services import Services, get_services, load_model_settings, load_settings
from utils import folder_dialog
from workspace import changes, place
from workspace.check import TASKS, VERSION, check

router = APIRouter()

_CHECK_PREFIX = "workspace-check:"


class CheckRequest(BaseModel):
    model: Optional[str] = Field(None, max_length=1000)  # Loaded first if it isn't yet


class ChosenWorkspace(BaseModel):
    path: Optional[str] = Field(None, max_length=4096)  # Null for none


async def _get_chat(db: AsyncSession, chat_id: int) -> Chat:
    chat = await db.get(Chat, chat_id)
    if chat is None:
        raise HTTPException(404, "Chat not found")
    return chat


async def _allowed(path: str) -> str:
    try:
        return str(await asyncio.to_thread(place.choose, path))
    except place.NotAllowed as error:
        raise HTTPException(422, str(error)) from error


async def _describe(db: AsyncSession, chat: Chat) -> Dict[str, Any]:
    rows: List[FileChange] = [
        *await changes.waiting(db, chat.id), *await changes.kept(db, chat.id)
    ]
    found = await asyncio.to_thread(lambda: [changes.describe(row) for row in rows])
    return {
        "path": chat.workspace,
        "waiting": [change for change in found if not change["kept"]],
        "kept": [change for change in found if change["kept"]],
    }


@router.get("/choosing")
async def choosing() -> Dict[str, bool]:
    """Whether the app can show a dialog for choosing a folder."""
    return {"dialog": folder_dialog.ask is not None}


@router.post("/choose")
async def choose_folder() -> Dict[str, Optional[str]]:
    """Let the person choose a folder. The path is null when they cancel."""
    if folder_dialog.ask is None:
        raise HTTPException(409, "Enter the path of the folder.")
    return {"path": await asyncio.to_thread(folder_dialog.ask)}


@router.post("/allowed")
async def allowed(chosen: ChosenWorkspace) -> Dict[str, str]:
    """The full path of a folder, or why no model may work there."""
    return {"path": await _allowed(chosen.path or "")}


@router.get("/check")
async def last_check(
    model: str = "", db: AsyncSession = Depends(get_db)
) -> Optional[Dict[str, Any]]:
    """How the last check of a model went, or null."""
    row = await db.get(Setting, _CHECK_PREFIX + model)
    return row.value if row and row.value.get("version") == VERSION else None


@router.post("/check")
async def check_model(
    connection: Request, request: Optional[CheckRequest] = None,
    services: Services = Depends(get_services), db: AsyncSession = Depends(get_db),
) -> Response:
    """
    Try a model, or the loaded one, on a few tasks. Streams `task` with each result, then `done` or
    `error`. Closing the connection stops it.
    """
    turn = await take_turn(
        services, db, connection, request.model if request else None, "Checking a model"
    )
    if turn is None:
        return Response(status_code=204)
    try:
        model = services.engine.model or ""
        settings = await load_settings(db)
        file = settings.find_model(model)
        facts = await asyncio.to_thread(gguf.facts_of_file, file) if file else gguf.Facts()
        sampling = (await load_model_settings(db, model)).for_reply(settings, facts.recommended)
    except BaseException:
        turn.release()
        raise

    async def stream() -> AsyncGenerator[str, None]:
        results: List[Dict[str, Any]] = []
        try:
            async with aclosing(check(services.engine, sampling)) as found:
                async for result in found:
                    results.append(result)
                    yield json.dumps({"type": "task", **result, "of": len(TASKS)}) + "\n"
            value = {
                "version": VERSION, "tasks": results, "checked_at": utcnow().isoformat(),
            }
            async with async_session_maker() as session:
                await session.merge(Setting(key=_CHECK_PREFIX + model, value=value))
                await session.commit()
            yield json.dumps({"type": "done"}) + "\n"
        except EngineError as error:
            yield json.dumps({"type": "error", "error": str(error)}) + "\n"

    return ClosingStream(stream(), turn.end, media_type="application/x-ndjson")


@router.get("/{chat_id}")
async def get_workspace(chat_id: int, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return await _describe(db, await _get_chat(db, chat_id))


@router.put("/{chat_id}")
async def put_workspace(
    chat_id: int, chosen: ChosenWorkspace, db: AsyncSession = Depends(get_db)
) -> Dict[str, Any]:
    """Choose the folder that the model may work in, or none."""
    chat = await _get_chat(db, chat_id)
    path = await _allowed(chosen.path) if chosen.path and chosen.path.strip() else None
    if path != chat.workspace:
        if chat_id in changes.busy:
            raise HTTPException(409, "Stop the reply first.")
        if await changes.waiting(db, chat_id):
            raise HTTPException(409, "Keep or discard the changes that wait first.")
        chat.workspace = path
        # Choosing a folder isn't activity, so keep the chat's place in the list.
        flag_modified(chat, "updated_at")
        await db.commit()
    return await _describe(db, chat)


@router.post("/{chat_id}/changes/{change_id}/{action}")
async def decide(
    chat_id: int, change_id: int, action: Literal["keep", "discard", "undo"],
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Keep a change, which writes the file, discard it, or undo one that was kept."""
    chat = await _get_chat(db, chat_id)
    row = await db.get(FileChange, change_id)
    if row is None or row.chat_id != chat_id or (row.kept_at is None) == (action == "undo"):
        raise HTTPException(404, "This change isn't there any more.")
    if chat_id in changes.busy:
        raise HTTPException(409, "Wait until the reply is finished, or stop it.")
    try:
        if action == "discard":
            await db.delete(row)
        elif action == "keep":
            await asyncio.to_thread(changes.keep, row)
        elif any(other.path == row.path for other in await changes.waiting(db, chat_id)):
            raise HTTPException(409, f"Keep or discard the newer change to {row.path} first.")
        else:
            await asyncio.to_thread(changes.undo, row)
    except changes.Changed as error:
        await db.commit()  # A change that can't be kept is compared to the new file now
        raise HTTPException(409, (
            f"{row.path} was changed in the meantime, so nothing was written. The comparison "
            "now shows the file as it is. Keeping the change replaces it."
            if action == "keep" else
            f"{row.path} was changed after you kept this, so it stays as it is."
        )) from error
    except place.NotAllowed as error:
        raise HTTPException(409, str(error)) from error
    except OSError as error:
        logger.warning("Couldn't write {}: {}", row.path, error)
        raise HTTPException(
            409, f"{row.path} couldn't be written: {error.strerror}. It may be open elsewhere."
        ) from error
    await db.commit()
    return await _describe(db, chat)
