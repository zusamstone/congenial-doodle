"""Reading files that are attached to a message."""
import asyncio
from pathlib import PurePath
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request

import attachments

router = APIRouter()


@router.post("/read")
async def read_file(name: str, request: Request) -> Dict[str, Any]:
    """The text of a file sent as the request's body. Nothing is stored."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > attachments.MAX_FILE:
            raise HTTPException(413, "This file is larger than 50 MB.")
    try:
        text = await asyncio.to_thread(attachments.read_text, name, bytes(data))
    except attachments.UnreadableFile as error:
        raise HTTPException(422, str(error)) from error
    return {"name": PurePath(name).name, "text": text, "tokens": attachments.about_tokens(text)}
