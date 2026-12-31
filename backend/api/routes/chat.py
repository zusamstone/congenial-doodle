"""Conversation routes, including streamed replies."""
import asyncio
import json
import re
from contextlib import aclosing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, AsyncGenerator, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, desc, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Receive, Scope, Send

import attachments
import compaction
import passages
from api.routes import models
from card import Gone, unless_gone
from card import Turn as CardTurn
from compaction import Turn
from database.db import async_session_maker, get_db, why_not_saved
from database.models import Chat, Folder, Message, Summary, utcnow
from engine.runtime import EngineError
from engine.server import ContextFullError
from hub import gguf
from services import (
    AppSettings,
    ReplyStyle,
    Services,
    get_services,
    load_model_settings,
    load_settings,
    load_style,
    save_style,
)
from workspace import changes, place
from workspace.run import instructions as with_workspace
from workspace.run import past_steps, work
from workspace.tools import Change, Workspace

router = APIRouter()

DEFAULT_TITLE = "New chat"
WORKSPACE_SHARE = 0.9  # Characters of a file per token of the chat, about a quarter of it


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]


class ChatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    pinned: bool
    folder_id: Optional[int]
    model: Optional[str]
    system_prompt: Optional[str]
    workspace: Optional[str]
    created_at: UtcDatetime
    updated_at: UtcDatetime


class AttachedFile(BaseModel):
    """A file with its text, or a picture as a data URL."""

    name: str = Field(min_length=1, max_length=255)
    text: Optional[str] = Field(None, min_length=1, max_length=attachments.MAX_TEXT)
    picture: Optional[str] = Field(None, max_length=8_000_000)

    @model_validator(mode="after")
    def _has_one(self) -> "AttachedFile":
        if (self.text is None) == (self.picture is None):
            raise ValueError("A file needs either a text or a picture.")
        if self.picture:
            attachments.read_picture(self.picture)
        return self


def _without_long_parts(extra: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    The interface shows the names of files, and fetches pictures when it needs them. Of a
    reply's other versions it only needs to know how many there are.
    """
    if not extra:
        return extra
    shown = {name: value for name, value in extra.items() if name != "others"}
    if "files" in extra:
        shown["files"] = [
            {"name": f["name"], "picture": bool(f.get("picture"))} for f in extra["files"]
        ]
    if extra.get("others"):
        shown["versions"] = len(extra["others"]) + 1
    return shown


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    thinking_content: Optional[str]
    tokens: Optional[int]
    extra: Annotated[Optional[Dict[str, Any]], AfterValidator(_without_long_parts)]
    created_at: UtcDatetime


class SummaryResponse(BaseModel):
    """A summary that stands in for every message up to and including `until`."""

    id: int
    until: int
    text: str
    created_at: UtcDatetime


class SummaryEdit(BaseModel):
    text: str = Field(min_length=1, max_length=50_000)


class SearchResult(BaseModel):
    chat_id: int
    snippet: str


class ChatCreate(BaseModel):
    title: str = Field(DEFAULT_TITLE, min_length=1, max_length=255)


class ChatUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    pinned: Optional[bool] = None
    folder_id: Optional[int] = None
    system_prompt: Optional[str] = Field(None, max_length=50_000)
    model: Optional[str] = Field(None, max_length=1000)  # What writes the next replies


class ReplyRequest(BaseModel):
    """
    Ask for a reply. With `content` this sends a message, without it the last
    reply gets another version. `replace_from` first removes that message and every
    later one, which is how an earlier message is edited. Its files stay attached
    unless `files` has others. `continue_reply` goes on with the last reply where it
    stopped.
    """

    content: Optional[str] = Field(None, min_length=1)
    replace_from: Optional[int] = None
    files: Optional[List[AttachedFile]] = Field(None, max_length=20)
    continue_reply: bool = False
    # The model that this chat uses. It is loaded again if something else took its place.
    model: Optional[str] = Field(None, max_length=1000)


class CompactRequest(BaseModel):
    model: Optional[str] = Field(None, max_length=1000)


class ReplyEdit(BaseModel):
    content: str = Field(min_length=1, max_length=1_000_000)


class VersionChoice(BaseModel):
    version: int = Field(ge=0)


class CopyRequest(BaseModel):
    """Copy the chat up to and including this message, or all of it."""

    until: Optional[int] = None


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


async def _get_summaries(db: AsyncSession, chat_id: int) -> List[Summary]:
    """Oldest first. Each one covers what the earlier ones do, and more."""
    result = await db.execute(
        select(Summary).where(Summary.chat_id == chat_id).order_by(Summary.id)
    )
    return list(result.scalars())


def _describe_summary(summary: Summary) -> SummaryResponse:
    return SummaryResponse(
        id=summary.id, until=summary.message_range["end"], text=summary.summary,
        created_at=summary.created_at,
    )


def _files(message: Message) -> List[Dict[str, Any]]:
    return (message.extra or {}).get("files", [])


async def _prune_unused_blobs(db: AsyncSession) -> None:
    """Remove attachment blobs that no remaining message references."""
    rows = await db.scalars(select(Message.extra).where(Message.extra.is_not(None)))
    keep = {
        file["blob"]
        for extra in rows
        for file in (extra or {}).get("files", [])
        if isinstance(file.get("blob"), str)
    }
    await asyncio.to_thread(attachments.prune_blobs, keep)


def _load_texts(
    messages: List[Message], until: int
) -> List[Tuple[int, int, passages.File]]:
    texts: List[Tuple[int, int, passages.File]] = []
    for message in messages:
        for index, file in enumerate(_files(message)):
            if file.get("picture"):
                continue
            text = attachments.load_file_text(file)
            if text is not None:
                texts.append(
                    (message.id, index, passages.File(file["name"], text, message.id <= until))
                )
    return texts


def _build_turns(
    messages: List[Message], until: int, whole_texts: Dict[Tuple[int, int], str]
) -> List[Turn]:
    turns: List[Turn] = []
    for message in messages:
        if message.id <= until:
            continue
        shown: List[Dict[str, Any]] = []
        for index, file in enumerate(_files(message)):
            if file.get("picture"):
                url = attachments.load_picture_url(file)
                if url:
                    shown.append({"name": file["name"], "picture": url})
                else:
                    shown.append({"name": file["name"]})
            elif (message.id, index) in whole_texts:
                shown.append({"name": file["name"], "text": whole_texts[(message.id, index)]})
            else:
                shown.append({"name": file["name"]})
        turns.append(Turn(
            message.id, message.role, attachments.with_files(message.content, shown),
            tuple(file["picture"] for file in shown if isinstance(file.get("picture"), str)),
        ))
    return turns


async def _what_the_model_sees(
    db: AsyncSession, chat_id: int, limit: int
) -> Tuple[Optional[str], List[Turn], List[str]]:
    """
    The newest summary, the messages after it, and the names of files that are too long
    for a chat of `limit` tokens. Of those, the newest question gets the parts that suit it.
    """
    summaries = await _get_summaries(db, chat_id)
    newest = summaries[-1] if summaries else None
    until = newest.message_range["end"] if newest else 0
    messages = [message for message in await _get_messages(db, chat_id) if message.content]
    texts = await asyncio.to_thread(_load_texts, messages, until)
    files = [file for _, _, file in texts]
    chosen = passages.choose_whole(files, limit)
    whole_texts = {texts[at][:2]: texts[at][2].text for at in chosen}
    searched = [file for at, file in enumerate(files) if at not in chosen]

    turns = await asyncio.to_thread(_build_turns, messages, until, whole_texts)
    questions = [message.content for message in messages if message.role == "user"]
    last = max((at for at, turn in enumerate(turns) if turn.role == "user"), default=None)
    if searched and last is not None:
        used = sum(attachments.about_tokens(files[at].text) for at in chosen)
        budget = int(max(limit * passages.FILES_SHARE - used, limit * passages.WHOLE_SHARE / 2))
        found = await asyncio.to_thread(passages.find, searched, questions, budget)
        if found:
            turns[last] = replace(turns[last], content=f"{found}\n\n{turns[last].content}")
    return newest.summary if newest else None, turns, [f.name for f in searched if not f.old]


def _limit(services: Services, settings: AppSettings) -> int:
    """How long the chat can get, in tokens."""
    context = services.engine.context or settings.context
    share = settings.compact_share if settings.compact else 1
    return compaction.trigger(context, share, settings.compact_tokens if settings.compact else None)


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
    if request.folder_id is not None and await db.get(Folder, request.folder_id) is None:
        raise HTTPException(404, "Folder not found")
    for name, value in changes.items():
        if value is not None or name in ("system_prompt", "folder_id"):
            setattr(chat, name, value)
    # Renaming or pinning isn't activity, so keep the chat's place in the list.
    chat.updated_at = _as_utc(chat.updated_at)
    await db.commit()
    return chat


@router.delete("/{chat_id}", status_code=204)
async def delete_chat(chat_id: int, db: AsyncSession = Depends(get_db)) -> None:
    await _get_chat(db, chat_id)
    await db.execute(delete(Chat).where(Chat.id == chat_id))
    # A later chat can get the same number, and must not get this one's style.
    await save_style(db, chat_id, ReplyStyle())
    await db.commit()
    await _prune_unused_blobs(db)


@router.get("/{chat_id}/style")
async def get_style(
    chat_id: int,
    model: Optional[str] = Query(None, max_length=1000),
    db: AsyncSession = Depends(get_db),
) -> ReplyStyle:
    """
    How replies in this chat are written when this model writes them. What is left out
    follows the model's settings.
    """
    await _get_chat(db, chat_id)
    return (await load_style(db, chat_id)).for_model(model)


@router.put("/{chat_id}/style")
async def put_style(
    chat_id: int,
    style: ReplyStyle,
    model: Optional[str] = Query(None, max_length=1000),
    db: AsyncSession = Depends(get_db),
) -> ReplyStyle:
    """Save the style. The creativity is kept for this model, and for this chat only."""
    await _get_chat(db, chat_id)
    stored = (await load_style(db, chat_id)).with_choice(style, model)
    await save_style(db, chat_id, stored)
    await db.commit()
    return stored.for_model(model)


@router.get("/{chat_id}/messages", response_model=List[MessageResponse])
async def list_messages(chat_id: int, db: AsyncSession = Depends(get_db)) -> List[Message]:
    await _get_chat(db, chat_id)
    return await _get_messages(db, chat_id)


@router.post("/{chat_id}/copy", response_model=ChatResponse, status_code=201)
async def copy_chat(
    chat_id: int, request: CopyRequest, db: AsyncSession = Depends(get_db)
) -> Chat:
    """Copy a chat, so that it can go another way while the original stays."""
    chat = await _get_chat(db, chat_id)
    messages = [
        message for message in await _get_messages(db, chat_id)
        if request.until is None or message.id <= request.until
    ]
    copy = Chat(
        title=f"{chat.title[:240]} (copy)", model=chat.model, system_prompt=chat.system_prompt,
        folder_id=chat.folder_id, workspace=chat.workspace,
    )
    db.add(copy)
    await db.flush()
    await save_style(db, copy.id, await load_style(db, chat_id))
    new_ids: Dict[int, int] = {}
    for message in messages:
        new = Message(
            chat_id=copy.id, role=message.role, content=message.content,
            thinking_content=message.thinking_content, tokens=message.tokens,
            extra=message.extra, created_at=message.created_at,
        )
        db.add(new)
        await db.flush()
        new_ids[message.id] = new.id
    for summary in await _get_summaries(db, chat_id):
        covered = summary.message_range
        if covered["start"] in new_ids and covered["end"] in new_ids:
            db.add(Summary(
                chat_id=copy.id, summary=summary.summary,
                message_range={name: new_ids[covered[name]] for name in ("start", "end")},
            ))
    await db.commit()
    return copy


@router.put("/{chat_id}/messages/{message_id}", response_model=MessageResponse)
async def edit_reply(
    chat_id: int, message_id: int, request: ReplyEdit, db: AsyncSession = Depends(get_db)
) -> Message:
    """Change what the model said. It takes that as its own words from then on."""
    message = await db.get(Message, message_id)
    if message is None or message.chat_id != chat_id or message.role != "assistant":
        raise HTTPException(404, "Reply not found")
    message.content = request.content
    message.extra = {**(message.extra or {}), "edited": True}
    await _forget_summaries(db, chat_id, message_id)
    await db.commit()
    return message


def _versions(message: Message) -> List[Dict[str, Any]]:
    """Everything the model wrote for this reply, oldest first, including what is shown."""
    extra = dict(message.extra or {})
    versions = list(extra.pop("others", []))
    versions.insert(extra.pop("version", 0), {
        "content": message.content, "thinking_content": message.thinking_content,
        "tokens": message.tokens, "extra": extra,
    })
    return versions


def _show_version(message: Message, versions: List[Dict[str, Any]], at: int) -> None:
    shown = versions[at]
    message.content = shown["content"]
    message.thinking_content = shown["thinking_content"]
    message.tokens = shown["tokens"]
    others = versions[:at] + versions[at + 1 :]
    message.extra = {**shown["extra"], **({"others": others, "version": at} if others else {})}


@router.post("/{chat_id}/messages/{message_id}/version", response_model=MessageResponse)
async def choose_version(
    chat_id: int, message_id: int, request: VersionChoice, db: AsyncSession = Depends(get_db)
) -> Message:
    """Go back to another version of a reply, which the model then takes as its own."""
    message = await db.get(Message, message_id)
    if message is None or message.chat_id != chat_id:
        raise HTTPException(404, "Reply not found")
    versions = _versions(message)
    if request.version >= len(versions):
        raise HTTPException(404, "There is no such version.")
    _show_version(message, versions, request.version)
    await _forget_summaries(db, chat_id, message_id)
    await db.commit()
    return message


async def _forget_summaries(db: AsyncSession, chat_id: int, message_id: int) -> None:
    """A summary that covers a changed message would still tell the model the old text."""
    for summary in await _get_summaries(db, chat_id):
        if summary.message_range["end"] >= message_id:
            await db.delete(summary)


@router.get("/{chat_id}/messages/{message_id}/pictures/{index}")
async def get_picture(
    chat_id: int, message_id: int, index: int, db: AsyncSession = Depends(get_db)
) -> Response:
    """A picture in a message, counted among all its files."""
    message = await db.get(Message, message_id)
    files = _files(message) if message and message.chat_id == chat_id else []
    if not 0 <= index < len(files) or not files[index].get("picture"):
        raise HTTPException(404, "Picture not found")
    loaded = await asyncio.to_thread(attachments.load_picture_bytes, files[index])
    if loaded is None:
        raise HTTPException(404, "Picture not found")
    kind, data = loaded
    return Response(
        data, media_type=kind,
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/{chat_id}/summaries", response_model=List[SummaryResponse])
async def list_summaries(
    chat_id: int, db: AsyncSession = Depends(get_db)
) -> List[SummaryResponse]:
    """Where the chat was shortened for the model, and what it sees instead."""
    await _get_chat(db, chat_id)
    return [_describe_summary(summary) for summary in await _get_summaries(db, chat_id)]


async def _get_summary(db: AsyncSession, chat_id: int, summary_id: int) -> Summary:
    summary = await db.get(Summary, summary_id)
    if summary is None or summary.chat_id != chat_id:
        raise HTTPException(404, "Summary not found")
    return summary


@router.put("/{chat_id}/summaries/{summary_id}", response_model=SummaryResponse)
async def edit_summary(
    chat_id: int, summary_id: int, request: SummaryEdit, db: AsyncSession = Depends(get_db)
) -> SummaryResponse:
    summary = await _get_summary(db, chat_id, summary_id)
    summary.summary = request.text
    await db.commit()
    return _describe_summary(summary)


@router.delete("/{chat_id}/summaries/{summary_id}", status_code=204)
async def delete_summary(
    chat_id: int, summary_id: int, db: AsyncSession = Depends(get_db)
) -> None:
    """Let the model see the messages themselves again, or the summary before this one."""
    await db.delete(await _get_summary(db, chat_id, summary_id))
    await db.commit()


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
    at some later point, and what was written of a stopped reply could be lost. Then it
    calls `after`, even if the stream never began.
    """

    def __init__(self, content: Any, after: Callable[[], Awaitable[None]], **options: Any) -> None:
        super().__init__(content, **options)
        self._after = after

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await self.body_iterator.aclose()  # type: ignore[attr-defined]
                finally:
                    await self._after()


async def take_turn(
    services: Services, db: AsyncSession, connection: Request, model: Optional[str],
    label: str = "Writing a reply",
) -> Optional[CardTurn]:
    """
    Wait until a chat may use the engine, with its own model loaded. None if the person
    pressed stop meanwhile.
    """
    await db.rollback()  # Waiting shouldn't keep a connection to the database busy
    try:
        turn = await unless_gone(
            connection, services.card.take("chat", label, brings_model=bool(model))
        )
    except Gone:
        return None
    try:
        state = services.engine.state()
        if model and (state["status"], state["model"]) != ("ready", model):
            # The interface loaded it before this, and asked the person if it seemed too big.
            await models.load(services, db, model, force=True)
        if services.engine.state()["status"] != "ready":
            raise HTTPException(409, "Load a model first.")
        return turn
    except BaseException:
        turn.release()
        raise


def _title_from(content: str) -> str:
    line = " ".join(content.split())
    return line if len(line) <= 60 else line[:57].rstrip() + "..."


def _event(kind: str, **data: Any) -> str:
    return json.dumps({"type": kind, **data}) + "\n"


def _prefix(system: str) -> List[Dict[str, str]]:
    return [{"role": "system", "content": system}] if system else []


async def _generate(
    services: Services, history: List[Dict[str, Any]], system: str, sampling: Dict[str, Any]
) -> AsyncGenerator[Dict[str, Any], None]:
    """
    Stream a reply, dropping the oldest messages if the conversation is too long. Then
    {left_out} says how many.
    """
    total = len(history)
    prefix = _prefix(system)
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


async def _shorten(
    services: Services, chat_id: int, turns: List[Turn], earlier: Optional[str],
    settings: AppSettings, characters_per_token: float,
) -> AsyncGenerator[Dict[str, Any], None]:
    """Sum up these messages and store that. Yields {progress}, then {saved}."""
    prompt = settings.compact_prompt.strip() or compaction.DEFAULT_PROMPT
    pieces = compaction.shorten(services.engine, turns, earlier, prompt, characters_per_token)
    async with aclosing(pieces):
        async for piece in pieces:
            if "summary" not in piece:
                yield piece
                continue
            async with async_session_maker() as session:
                if await session.get(Message, turns[-1].id) is None:
                    return  # The chat was deleted in the meantime
                summary = Summary(
                    chat_id=chat_id, summary=piece["summary"],
                    message_range={"start": turns[0].id, "end": turns[-1].id},
                )
                session.add(summary)
                await session.commit()
                yield {"saved": _describe_summary(summary)}


async def _shorten_if_long(
    services: Services, chat_id: int, turns: List[Turn], earlier: Optional[str],
    system: str, settings: AppSettings,
) -> AsyncGenerator[Dict[str, Any], None]:
    """
    Shorten the chat when it has reached the length that the person chose. Yields
    {progress}, then {saved}, or {failed} if the model didn't manage to.
    """
    context = services.engine.context
    if not settings.compact or not context or len(turns) < 2:
        return
    limit = compaction.trigger(context, settings.compact_share, settings.compact_tokens)
    prefix = _prefix(compaction.system_with(system, earlier))
    messages = prefix + [turn.message() for turn in turns]
    pictures = sum(len(turn.pictures) for turn in turns) if services.engine.sees_pictures else 0
    upper_bound = (
        sum(len(message["content"].encode("utf-8")) for message in messages)
        + 32 * len(messages) + 64 + pictures * attachments.PICTURE_TOKENS
    )
    if upper_bound < limit:
        return
    tokens = await services.engine.count_tokens(messages)
    if pictures and tokens + pictures * attachments.PICTURE_TOKENS >= limit:
        tokens = max(tokens, limit)
    if tokens < limit:
        return
    per_token = max(1.0, sum(len(message["content"]) for message in messages) / tokens)
    old, _ = compaction.split(turns, int(limit * compaction.KEEP_SHARE * per_token))
    if sum(len(turn.content) for turn in old) < limit * compaction.WORTH_SHARE * per_token:
        return
    try:
        pieces = _shorten(services, chat_id, old, earlier, settings, per_token)
        async with aclosing(pieces):
            async for piece in pieces:
                yield piece
    except EngineError as error:
        # The reply still works without it, by leaving out the oldest messages.
        logger.warning("Couldn't shorten chat {}: {}", chat_id, error)
        yield {"failed": True}


@router.post("/{chat_id}/compact")
async def compact(
    chat_id: int, connection: Request, request: Optional[CompactRequest] = None,
    services: Services = Depends(get_services), db: AsyncSession = Depends(get_db),
) -> Response:
    """
    Shorten the chat now, all but the last question and its answer. Streams
    `shortening` with the progress, then `shortened` or `error`.
    """
    await _get_chat(db, chat_id)
    turn = await take_turn(services, db, connection, request.model if request else None)
    if turn is None:
        return Response(status_code=204)
    try:
        return await _compact(chat_id, services, db, turn)
    except BaseException:
        turn.release()
        raise


async def _compact(
    chat_id: int, services: Services, db: AsyncSession, turn: CardTurn
) -> StreamingResponse:
    settings = await load_settings(db)
    earlier, turns, _ = await _what_the_model_sees(db, chat_id, _limit(services, settings))
    old, _ = compaction.split(turns, 0)
    if not old:
        raise HTTPException(400, "There is nothing to shorten yet.")

    async def stream() -> AsyncGenerator[str, None]:
        tokens = await services.engine.count_tokens([turn.message() for turn in old])
        per_token = max(1.0, sum(len(turn.content) for turn in old) / max(1, tokens))
        try:
            pieces = _shorten(services, chat_id, old, earlier, settings, per_token)
            async with aclosing(pieces):
                async for piece in pieces:
                    yield _shortening_event(piece)
        except EngineError as error:
            yield _event("error", error=str(error))

    return ClosingStream(stream(), turn.end, media_type="application/x-ndjson")


def _shortening_event(piece: Dict[str, Any]) -> str:
    if "saved" in piece:
        return _event("shortened", summary=piece["saved"].model_dump(mode="json"))
    return _event("shortening", progress=piece["progress"])


@router.post("/{chat_id}/reply")
async def reply(
    chat_id: int,
    request: ReplyRequest,
    connection: Request,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """
    Stream a reply as one JSON object per line: `user`, `thinking`, `text`, and
    finally `done` or `error`. In a workspace, `step` tells about every tool that was used.
    A long chat first gets `shortening` and `shortened`.
    Closing the connection stops the reply and keeps what was written so far.
    """
    await _get_chat(db, chat_id)
    turn = await take_turn(services, db, connection, request.model)
    if turn is None:
        return Response(status_code=204)
    try:
        return await _reply(chat_id, request, services, db, turn)
    except BaseException:
        turn.release()
        raise


async def _reply(
    chat_id: int, request: ReplyRequest, services: Services, db: AsyncSession, turn: CardTurn
) -> StreamingResponse:
    chat = await _get_chat(db, chat_id)
    root: Optional[Path] = None
    if chat.workspace and not request.continue_reply:
        root = await asyncio.to_thread(place.still_there, chat.workspace)
        if root is None:
            raise HTTPException(
                409, f"The workspace {chat.workspace} can't be opened. Choose another, or none."
            )
    settings = await load_settings(db)
    chosen = await load_model_settings(db, services.engine.model or "")
    file = settings.find_model(services.engine.model or "")
    facts = await asyncio.to_thread(gguf.facts_of_file, file) if file else gguf.Facts()
    style = (await load_style(db, chat_id)).for_model(services.engine.model)
    sampling = chosen.with_style(style).for_reply(
        settings, facts.recommended
    )

    raw_files = [file.model_dump(exclude_none=True) for file in request.files or []]
    files = await asyncio.to_thread(attachments.store_files, raw_files)
    if request.replace_from is not None:
        replaced = await db.get(Message, request.replace_from)
        if request.files is None and replaced and replaced.chat_id == chat_id:
            files = (replaced.extra or {}).get("files", [])
        await db.execute(
            delete(Message).where(Message.chat_id == chat_id, Message.id >= request.replace_from)
        )
        await _forget_summaries(db, chat_id, request.replace_from)
        await changes.take_back(db, chat_id, request.replace_from)
    question = 0  # The message that this reply answers
    user_message: Optional[Message] = None
    unfinished: Optional[Message] = None
    replaced_ids: List[int] = []
    if request.continue_reply:
        existing = await _get_messages(db, chat_id)
        if not existing or existing[-1].role != "assistant":
            raise HTTPException(400, "There is no reply to continue.")
        unfinished = existing[-1]
    elif request.content is not None:
        user_message = Message(
            chat_id=chat_id, role="user", content=request.content,
            extra={"files": files} if files else None,
        )
        db.add(user_message)
        await db.flush()
        question = user_message.id
        if chat.title == DEFAULT_TITLE:
            chat.title = _title_from(request.content)
    else:
        existing = await _get_messages(db, chat_id)
        # Kept until there is a new one, and after that as another version.
        while existing and existing[-1].role == "assistant":
            replaced_ids.append(existing.pop().id)
        if not existing:
            raise HTTPException(400, "There is no message to reply to.")
        question = existing[-1].id
        await changes.take_back(db, chat_id, question)
    model = services.engine.model
    chat.model = model
    chat.updated_at = utcnow()
    await db.commit()
    if request.replace_from is not None:
        await _prune_unused_blobs(db)

    earlier, turns, partly_read = await _what_the_model_sees(
        db, chat_id, _limit(services, settings)
    )
    turns = [turn for turn in turns if turn.id not in replaced_ids]
    started: List[Dict[str, Any]] = []  # llama.cpp goes on with a reply at the end
    if unfinished:
        turns = [turn for turn in turns if turn.id != unfinished.id]
        started = [{
            "role": "assistant", "content": unfinished.content,
            "reasoning_content": unfinished.thinking_content or "",
        }]
    unfinished_id = unfinished.id if unfinished else None
    system = settings.system_prompt if chat.system_prompt is None else chat.system_prompt
    title = chat.title
    workspace: Optional[Workspace] = None
    earlier_steps: Dict[int, List[Dict[str, Any]]] = {}
    if root:
        workspace = Workspace(
            root, room=int((services.engine.context or settings.context) * WORKSPACE_SHARE)
        )
        earlier_steps = {
            message.id: (message.extra or {}).get("steps") or []
            for message in await _get_messages(db, chat_id)
        }
    sent = MessageResponse.model_validate(user_message) if user_message else None

    async def stream() -> AsyncGenerator[str, None]:
        text, thinking, stats, left_out = "", "", {}, 0
        summary, recent = earlier, turns
        saved: Optional[MessageResponse] = None
        steps: List[Dict[str, Any]] = []
        stopped: Optional[str] = None
        not_shortened = False

        async def store_changes() -> None:
            if root and workspace:
                async with async_session_maker() as session:
                    if await session.get(Chat, chat_id) is not None:
                        await changes.store(session, chat_id, root, question, workspace.changes)

        async def save() -> Optional[MessageResponse]:
            if not text and not thinking and not steps:
                return None
            async with async_session_maker() as session:
                if await session.get(Chat, chat_id) is None:
                    return None  # The chat was deleted while the reply was being written
                existing_id = unfinished_id or (replaced_ids[-1] if replaced_ids else None)
                message = (
                    await session.get(Message, existing_id) if existing_id
                    else Message(chat_id=chat_id, role="assistant", content="")
                )
                if message is None:
                    return None
                versions = _versions(message) if replaced_ids else []
                if versions:
                    empty = {"content": "", "thinking_content": None, "tokens": None, "extra": {}}
                    versions.append(empty)
                    _show_version(message, versions, len(versions) - 1)
                    message.created_at = utcnow()
                message.content += text
                message.thinking_content = (message.thinking_content or "") + thinking or None
                message.tokens = (message.tokens or 0) + stats.get("tokens", 0) or None
                message.extra = {
                    **(message.extra or {}),
                    "model": model, "tokens_per_second": stats.get("tokens_per_second"),
                    "context_used": stats.get("context_used"),
                    "left_out": left_out, "cut": stats.get("cut", False),
                    "partly_read": partly_read,
                    **({"steps": steps} if steps else {}),
                    **({"stopped": stopped} if stopped else {}),
                    **({"not_shortened": True} if not_shortened else {}),
                }
                session.add(message)
                await session.commit()
                return MessageResponse.model_validate(message)

        yield _event("user", title=title, message=sent.model_dump(mode="json") if sent else None)
        finished = False
        if workspace:
            changes.busy.add(chat_id)
        try:
            if workspace:
                async with async_session_maker() as session:
                    workspace.changes = {
                        row.path: Change(row.before, row.after)
                        for row in await changes.waiting(session, chat_id)
                    }
            shortening = _shorten_if_long(services, chat_id, turns, earlier, system, settings)
            async with aclosing(shortening):
                async for piece in shortening:
                    if "failed" in piece:
                        not_shortened = True
                        continue
                    if "saved" in piece:
                        summary = piece["saved"].text
                        recent = [turn for turn in turns if turn.id > piece["saved"].until]
                    yield _shortening_event(piece)
            sees = services.engine.sees_pictures
            history: List[Dict[str, Any]] = []
            for turn in recent:
                history += past_steps(earlier_steps.get(turn.id, []), turn.id)
                history.append(turn.message_with_pictures() if sees else turn.message())
            history += started
            instructions = compaction.system_with(system, summary)
            if workspace and root:
                writing = work(
                    services.engine, history,
                    with_workspace(instructions, root.name, list(workspace.changes)),
                    sampling, workspace, store_changes,
                )
            else:
                writing = _generate(services, history, instructions, sampling)
            async with aclosing(writing) as pieces:
                async for piece in pieces:
                    if "text" in piece:
                        text += piece["text"]
                        yield _event("text", text=piece["text"])
                    elif "thinking" in piece:
                        thinking += piece["thinking"]
                        yield _event("thinking", text=piece["thinking"])
                    elif "left_out" in piece:
                        left_out = piece["left_out"]
                    elif "step" in piece:
                        steps.append(piece["step"])
                        yield _event("step", step=piece["step"])
                    elif "stopped" in piece:
                        stopped = piece["stopped"]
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
        except OperationalError as error:
            finished = True
            logger.exception("Couldn't save a reply")
            yield _event("error", error=why_not_saved(error))
        finally:
            if not finished:
                # The person pressed stop. Shield the save from that cancellation.
                with anyio.CancelScope(shield=True):
                    try:
                        await save()
                    except Exception:
                        logger.exception("Couldn't save a stopped reply")
            changes.busy.discard(chat_id)

    return ClosingStream(stream(), turn.end, media_type="application/x-ndjson")
