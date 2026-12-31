"""Makes pictures in a chat, with an image app that the person runs."""
import asyncio
import base64
from contextlib import aclosing
from typing import Any, AsyncGenerator, Dict, List, Optional

import psutil
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

import attachments
from api.routes.chat import (
    DEFAULT_TITLE,
    ClosingStream,
    MessageResponse,
    _event,
    _forget_summaries,
    _get_chat,
    _get_messages,
    _prune_unused_blobs,
    _show_version,
    _title_from,
    _versions,
)
from built_in_images import open_app
from database.db import async_session_maker, get_db, why_not_saved
from database.models import Chat, Message, utcnow
from engine.runtime import EngineError
from hub import fit
from image_apps import ComfyUI, ImageAppError, NothingChosen
from image_prompts import LIST_SAMPLING, Kind, PromptWording, join, tidy, wording
from services import NO_THINKING, Services, get_services, load_settings, load_workflow
from utils.hardware_detection import free_graphics_memory

router = APIRouter()

EARLIER_MESSAGES = 6
EARLIER_CHARACTERS = 600  # Of each message. What a picture shows is rarely further down.


class PictureRequest(BaseModel):
    """
    Ask for a picture. Without `content` the last one is made again as another version.
    `replace_from` first removes that message and every later one. With `description` the
    image app gets exactly these words, which is how a description is edited.
    """

    content: Optional[str] = Field(None, min_length=1, max_length=20_000)
    replace_from: Optional[int] = None
    description: Optional[str] = Field(None, min_length=1, max_length=20_000)
    # The id of a style, or empty for none. Without it, a picture that is made again keeps
    # its style, and a new one gets the usual style.
    style: Optional[str] = Field(None, max_length=50)


async def describe(
    services: Services, messages: List[Message], kind: Kind, words: PromptWording,
    style: str = "",
) -> Optional[str]:
    """
    Let the chat model write what the image model gets, since that one can't look back:
    "now at night" only means something in the chat. It also turns the request into the
    form that this kind of image model understands. None if there is no use in it.
    """
    lines = [
        f"{'Person' if message.role == 'user' else 'Answer'}: "
        f"{message.content[:EARLIER_CHARACTERS]}"
        for message in messages[-EARLIER_MESSAGES - 1 : -1] if message.content
    ]
    earlier = "\n".join(lines)
    request = (f"Conversation so far:\n{earlier}\n\n" if earlier else "") + (
        f"The person now asks for this picture:\n{messages[-1].content}"
    )
    if style:
        request += f"\n\nThis style gets added later, so describe nothing against it:\n{style}"
    text, cut = "", False
    pieces = services.engine.chat(
        [{"role": "system", "content": words.instruction}, {"role": "user", "content": request}],
        {
            "temperature": 0.5, "max_tokens": 300, **NO_THINKING,
            **({} if kind == "sentences" else LIST_SAMPLING),
        },
    )
    async with aclosing(pieces):
        async for piece in pieces:
            text += piece.get("text", "")
            cut = cut or piece.get("stats", {}).get("cut", False)
    if cut and kind != "sentences" and "," in text:
        text, cut = text.rpartition(",")[0], False  # A shorter list is as good
    # Small models often repeat the style, which is added anyway.
    return None if cut else tidy(text, kind, f"{words.before}, {style}") or None


async def _both_fit(services: Services, needed: Optional[fit.Estimate]) -> bool:
    memory = services.engine.state().get("memory") or {}
    if services.engine.state()["status"] != "ready" or not memory:
        return False
    on_gpu, free = memory.get("gpu", 0), await asyncio.to_thread(free_graphics_memory)
    if needed is None:
        return fit.room_for_pictures(on_gpu, free)
    return fit.room_beside(needed, on_gpu, free, psutil.virtual_memory().available)


async def _nothing_after() -> None:
    """The graphics card goes back inside the stream."""


@router.post("/{chat_id}/picture")
async def make_picture(
    chat_id: int,
    request: PictureRequest,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """
    Make a picture. Streams `user`, then `picture` with the stage and how far it is, and
    finally `done` or `error`. Closing the connection stops it.
    """
    chat = await _get_chat(db, chat_id)
    chosen = await load_settings(db)
    settings = chosen.images
    workflow = await load_workflow(db)
    try:
        app = await open_app(services, chosen)
    except NothingChosen as error:
        raise HTTPException(409, str(error)) from error
    except ImageAppError as error:
        raise HTTPException(502, str(error)) from error
    try:
        if request.replace_from is not None:
            await db.execute(delete(Message).where(
                Message.chat_id == chat_id, Message.id >= request.replace_from
            ))
            await _forget_summaries(db, chat_id, request.replace_from)
        user_message: Optional[Message] = None
        existing = await _get_messages(db, chat_id)
        replaced: Optional[int] = None
        if request.content is not None:
            user_message = Message(
                chat_id=chat_id, role="user", content=request.content,
                # Remembered here, so that it also counts after an error.
                extra={"picture": {
                    "style": settings.style if request.style is None else request.style
                }},
            )
            db.add(user_message)
            existing.append(user_message)
            if chat.title == DEFAULT_TITLE:
                chat.title = _title_from(request.content)
        else:
            while existing and existing[-1].role == "assistant":
                replaced = existing.pop().id
            if not existing:
                raise HTTPException(400, "There is no message to make a picture of.")
        chat.updated_at = utcnow()
        await db.commit()
        if request.replace_from is not None:
            await _prune_unused_blobs(db)
    except BaseException:
        await app.close()
        raise
    asked = (existing[-1].extra or {}).get("picture") or {}
    style_id = asked.get("style", settings.style) if request.style is None else request.style
    style = next((one for one in settings.all_styles() if one.id == style_id), None)
    shown_style = {"style": {"id": style.id, "name": style.name}} if style else {}
    title = chat.title
    sent = MessageResponse.model_validate(user_message) if user_message else None

    async def save(picture: bytes, description: str) -> Optional[MessageResponse]:
        kind = "png" if picture.startswith(b"\x89PNG") else "jpeg"
        url = f"data:image/{kind};base64,{base64.b64encode(picture).decode()}"
        name = f"picture.{'png' if kind == 'png' else 'jpg'}"
        files = await asyncio.to_thread(
            attachments.store_files, [{"name": name, "picture": url}]
        )
        async with async_session_maker() as session:
            if await session.get(Chat, chat_id) is None:
                return None  # The chat was deleted in the meantime
            new: Dict[str, Any] = {
                "content": description, "thinking_content": None, "tokens": None,
                "extra": {"files": files, "made_with": app.name, **shown_style},
            }
            message = await session.get(Message, replaced) if replaced else None
            versions = _versions(message) if message else []
            message = message or Message(chat_id=chat_id, role="assistant", content="")
            _show_version(message, [*versions, new], len(versions))
            message.created_at = utcnow()
            session.add(message)
            await session.commit()
            return MessageResponse.model_validate(message)

    async def stream() -> AsyncGenerator[str, None]:
        yield _event("user", title=title, message=sent.model_dump(mode="json") if sent else None)
        lent = leaves = False

        async def release() -> None:
            services.image_note = await app.release(leaves)

        try:
            own = workflow if isinstance(app, ComfyUI) else None
            kind = (await app.reads(settings, own)).kind
            words = wording(kind, settings.wordings)
            look = style.for_kind(kind) if style else ""
            description = request.description or existing[-1].content
            if settings.describe and not request.description:
                yield _event("picture", stage="describing", progress=None)
                turn = await services.card.take("chat", "Describing a picture")
                try:
                    if services.engine.state()["status"] == "ready":
                        description = await describe(
                            services, existing, kind, words, look
                        ) or description
                except EngineError as error:
                    # The person's own words do as well.
                    logger.warning("Couldn't describe a picture: {}", error)
                finally:
                    turn.release()
            async with aclosing(app.set_up()) as downloading:
                async for progress in downloading:
                    yield _event("picture", stage="setting_up", progress=progress)
            leaves = settings.make_room and not await _both_fit(
                services, await app.estimate(settings)
            )
            yield _event("picture", stage="making_room", progress=None)
            async with services.lend_card("Making a picture", leaves, release) as turn:
                lent = True
                picture: Optional[bytes] = None
                whole = join(words.before, description, look)
                # A workflow of the person's own avoids what they put there already.
                avoid = join("" if own else words.avoid, style.avoid if style else "")
                async with aclosing(app.make(whole, avoid, settings, own)) as steps:
                    while step := await turn.run(anext(steps, None)):
                        if "picture" in step:
                            picture = step["picture"]
                        else:
                            yield _event("picture", stage="making", progress=step["progress"])
                if picture is None:
                    raise ImageAppError(f"{app.name} finished without a picture.")
            saved = await save(picture, description)
            yield _event("done", message=saved.model_dump(mode="json") if saved else None)
        except (ImageAppError, EngineError) as error:
            yield _event("error", error=str(error))
        except OperationalError as error:
            logger.exception("Couldn't save a picture")
            yield _event("error", error=why_not_saved(error))
        finally:
            if not lent:
                await app.close()

    return ClosingStream(stream(), _nothing_after, media_type="application/x-ndjson")
