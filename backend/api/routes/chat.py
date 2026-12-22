"""Conversation routes, including streamed replies."""
import json
import re
from contextlib import aclosing
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Annotated, Any, AsyncGenerator, Dict, List, Optional
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import delete, desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Receive, Scope, Send

import attachments
from database.db import async_session_maker, get_db
from database.models import Chat, Message, utcnow
from engine.runtime import EngineError
from engine.server import ContextFullError
from services import (
    AppSettings,
    Services,
    get_services,
    load_model_settings,
    load_settings,
)

router = APIRouter()

DEFAULT_TITLE = "New chat"


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]


class ChatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    pinned: bool
    model: Optional[str]
    system_prompt: Optional[str]
    created_at: UtcDatetime
    updated_at: UtcDatetime


class AttachedFile(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    text: str = Field(min_length=1, max_length=attachments.MAX_TEXT)


def _without_file_text(extra: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The interface only shows the names of files, and their text can be long."""
    if not extra or "files" not in extra:
        return extra
    return {**extra, "files": [{"name": file["name"]} for file in extra["files"]]}


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    thinking_content: Optional[str]
    tokens: Optional[int]
    extra: Annotated[Optional[Dict[str, Any]], AfterValidator(_without_file_text)]
    created_at: UtcDatetime


class SearchResult(BaseModel):
    chat_id: int
    snippet: str


class ChatCreate(BaseModel):
    title: str = Field(DEFAULT_TITLE, min_length=1, max_length=255)


class ChatUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    pinned: Optional[bool] = None
    system_prompt: Optional[str] = Field(None, max_length=50_000)


class ReplyRequest(BaseModel):
    """
    Ask for a reply. With `content` this sends a message, without it the last
    reply is written again. `replace_from` first removes that message and every
    later one, which is how an earlier message is edited. Its files stay attached
    unless `files` has others.
    """

    content: Optional[str] = Field(None, min_length=1)
    replace_from: Optional[int] = None
    files: Optional[List[AttachedFile]] = Field(None, max_length=20)


async def _get_chat(db: AsyncSession, chat_id: int) -> Chat:
    chat = await db.get(Chat, chat_id)
    if chat is None:
        raise HTTPException(404, "Chat not found")
    return chat


async def _get_messages(db: AsyncSession, chat_id: int) -> List[Message]:
    result = await db.execute(
        select(Message).where(Message.chat_id == chat_id).order_by(Message.id)
    )
    return list(result.scalars())


@router.get("/", response_model=List[ChatResponse])
async def list_chats(db: AsyncSession = Depends(get_db)) -> List[Chat]:
    """List chats, pinned first, then newest first."""
    result = await db.execute(select(Chat).order_by(desc(Chat.pinned), desc(Chat.updated_at)))
    return list(result.scalars())


def _snippet(content: str, query: str) -> str:
    """The words around what was searched for."""
    line = " ".join(content.split())
    at = max(0, line.lower().find(query.lower()))
    start = max(0, at - 30)
    end = at + len(query) + 60
    return ("..." if start else "") + line[start:end] + ("..." if end < len(line) else "")


@router.get("/search", response_model=List[SearchResult])
async def search_messages(
    q: Annotated[str, Query(min_length=2, max_length=200)], db: AsyncSession = Depends(get_db)
) -> List[SearchResult]:
    """Find chats by what was written in them, with the newest match of each."""
    result = await db.execute(
        select(Message.chat_id, Message.content)
        .where(Message.content.icontains(q.strip(), autoescape=True))
        .order_by(desc(Message.id))
        .limit(1000)
    )
    found: Dict[int, SearchResult] = {}
    for chat_id, content in result:
        if chat_id not in found:
            found[chat_id] = SearchResult(chat_id=chat_id, snippet=_snippet(content, q.strip()))
    return list(found.values())


@router.post("/", response_model=ChatResponse, status_code=201)
async def create_chat(request: ChatCreate, db: AsyncSession = Depends(get_db)) -> Chat:
    chat = Chat(title=request.title)
    db.add(chat)
    await db.commit()
    return chat


@router.patch("/{chat_id}", response_model=ChatResponse)
async def update_chat(
    chat_id: int, request: ChatUpdate, db: AsyncSession = Depends(get_db)
) -> Chat:
    chat = await _get_chat(db, chat_id)
    changes = request.model_dump(exclude_unset=True)
    for name, value in changes.items():
        if value is not None or name == "system_prompt":
            setattr(chat, name, value)
    # Renaming or pinning isn't activity, so keep the chat's place in the list.
    chat.updated_at = _as_utc(chat.updated_at)
    await db.commit()
    return chat


@router.delete("/{chat_id}", status_code=204)
async def delete_chat(chat_id: int, db: AsyncSession = Depends(get_db)) -> None:
    await _get_chat(db, chat_id)
    await db.execute(delete(Chat).where(Chat.id == chat_id))
    await db.commit()


@router.get("/{chat_id}/messages", response_model=List[MessageResponse])
async def list_messages(chat_id: int, db: AsyncSession = Depends(get_db)) -> List[Message]:
    await _get_chat(db, chat_id)
    return await _get_messages(db, chat_id)


@router.get("/{chat_id}/export")
async def export_chat(chat_id: int, db: AsyncSession = Depends(get_db)) -> Response:
    """The chat as a Markdown file, which any text editor opens."""
    chat = await _get_chat(db, chat_id)
    parts = [f"# {chat.title}"]
    for message in await _get_messages(db, chat_id):
        name = "You"
        if message.role == "assistant":
            model = (message.extra or {}).get("model")
            name = PurePosixPath(model).stem if model else "Model"
        files = "".join(
            f"*Attached: {file['name']}*\n\n" for file in (message.extra or {}).get("files", [])
        )
        parts.append(f"**{name}**\n\n{files}{message.content}")
    # Windows doesn't allow these characters in file names, nor a name that ends in a dot.
    name = re.sub(r'[ \\/:*?"<>|\x00-\x1f]+', " ", chat.title).strip(" .") or "Chat"
    return Response(
        "\n\n".join(parts) + "\n",
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.md"},
    )


class ClosingStream(StreamingResponse):
    """
    Closes its source as soon as the person disconnects. Otherwise Python does that
    at some later point, and what was written of a stopped reply could be lost.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.body_iterator.aclose()  # type: ignore[attr-defined]


def _title_from(content: str) -> str:
    line = " ".join(content.split())
    return line if len(line) <= 60 else line[:57].rstrip() + "..."


def _event(kind: str, **data: Any) -> str:
    return json.dumps({"type": kind, **data}) + "\n"


async def _generate(
    services: Services, history: List[Dict[str, str]], system: str, settings: AppSettings
) -> AsyncGenerator[Dict[str, Any], None]:
    """
    Stream a reply, dropping the oldest messages if the conversation is too long. Then
    {left_out} says how many.
    """
    total = len(history)
    sampling = {"temperature": settings.temperature, "top_p": settings.top_p}
    prefix = [{"role": "system", "content": system}] if system else []
    while True:
        try:
            async with aclosing(services.engine.chat(prefix + history, sampling)) as pieces:
                async for piece in pieces:
                    yield piece
            if len(history) < total:
                yield {"left_out": total - len(history)}
            return
        except ContextFullError:
            # Keep starting on a question, as many chat templates require it.
            rest = history[1:]
            while rest and rest[0]["role"] != "user":
                rest = rest[1:]
            if not rest:
                raise
            history = rest


@router.post("/{chat_id}/reply")
async def reply(
    chat_id: int,
    request: ReplyRequest,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """
    Stream a reply as one JSON object per line: `user`, `thinking`, `text`, and
    finally `done` or `error`. Closing the connection stops the reply and keeps
    what was written so far.
    """
    chat = await _get_chat(db, chat_id)
    if services.engine.state()["status"] != "ready":
        raise HTTPException(409, "Load a model first.")
    settings = await load_settings(db)
    chosen = await load_model_settings(db, services.engine.model or "")
    if chosen.temperature is not None:
        settings = settings.model_copy(update={"temperature": chosen.temperature})

    files = [file.model_dump() for file in request.files or []]
    if request.replace_from is not None:
        replaced = await db.get(Message, request.replace_from)
        if request.files is None and replaced and replaced.chat_id == chat_id:
            files = (replaced.extra or {}).get("files", [])
        await db.execute(
            delete(Message).where(Message.chat_id == chat_id, Message.id >= request.replace_from)
        )
    user_message: Optional[Message] = None
    if request.content is not None:
        user_message = Message(
            chat_id=chat_id, role="user", content=request.content,
            extra={"files": files} if files else None,
        )
        db.add(user_message)
        if chat.title == DEFAULT_TITLE:
            chat.title = _title_from(request.content)
    else:
        existing = await _get_messages(db, chat_id)
        while existing and existing[-1].role == "assistant":
            await db.delete(existing.pop())
        if not existing:
            raise HTTPException(400, "There is no message to reply to.")
    model = services.engine.model
    chat.model = model
    chat.updated_at = utcnow()
    await db.commit()

    history = [
        {
            "role": message.role,
            "content": attachments.with_files(
                message.content, (message.extra or {}).get("files", [])
            ),
        }
        for message in await _get_messages(db, chat_id)
        if message.content
    ]
    system = settings.system_prompt if chat.system_prompt is None else chat.system_prompt
    title = chat.title
    sent = MessageResponse.model_validate(user_message) if user_message else None

    async def stream() -> AsyncGenerator[str, None]:
        text, thinking, stats, left_out = "", "", {}, 0
        saved: Optional[MessageResponse] = None

        async def save() -> Optional[MessageResponse]:
            if not text and not thinking:
                return None
            async with async_session_maker() as session:
                if await session.get(Chat, chat_id) is None:
                    return None  # The chat was deleted while the reply was being written
                message = Message(
                    chat_id=chat_id, role="assistant", content=text,
                    thinking_content=thinking or None, tokens=stats.get("tokens"),
                    extra={
                        "model": model, "tokens_per_second": stats.get("tokens_per_second"),
                        "left_out": left_out,
                    },
                )
                session.add(message)
                await session.commit()
                return MessageResponse.model_validate(message)

        yield _event("user", title=title, message=sent.model_dump(mode="json") if sent else None)
        finished = False
        try:
            async with aclosing(_generate(services, history, system, settings)) as pieces:
                async for piece in pieces:
                    if "text" in piece:
                        text += piece["text"]
                        yield _event("text", text=piece["text"])
                    elif "thinking" in piece:
                        thinking += piece["thinking"]
                        yield _event("thinking", text=piece["thinking"])
                    elif "left_out" in piece:
                        left_out = piece["left_out"]
                    else:
                        known = {k: v for k, v in piece["stats"].items() if v is not None}
                        stats = {**stats, **known}
            finished = True
            saved = await save()
            yield _event("done", message=saved.model_dump(mode="json") if saved else None)
        except EngineError as error:
            finished = True
            await save()
            yield _event("error", error=str(error))
        finally:
            if not finished:
                # The person pressed stop. Shield the save from that cancellation.
                with anyio.CancelScope(shield=True):
                    try:
                        await save()
                    except Exception:
                        logger.exception("Couldn't save a stopped reply")

    return ClosingStream(stream(), media_type="application/x-ndjson")
