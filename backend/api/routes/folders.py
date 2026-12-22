"""Folders for chats."""
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from typing_extensions import Annotated

from database.db import get_db
from database.models import Chat, Folder

router = APIRouter()


class FolderName(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class FolderResponse(FolderName):
    model_config = ConfigDict(from_attributes=True)

    id: int


async def _get_folder(db: AsyncSession, folder_id: int) -> Folder:
    folder = await db.get(Folder, folder_id)
    if folder is None:
        raise HTTPException(404, "Folder not found")
    return folder


@router.get("/", response_model=List[FolderResponse])
async def list_folders(db: AsyncSession = Depends(get_db)) -> List[Folder]:
    return list((await db.execute(select(Folder).order_by(Folder.name))).scalars())


@router.post("/", response_model=FolderResponse, status_code=201)
async def create_folder(request: FolderName, db: AsyncSession = Depends(get_db)) -> Folder:
    folder = Folder(name=request.name)
    db.add(folder)
    await db.commit()
    return folder


@router.put("/{folder_id}", response_model=FolderResponse)
async def rename_folder(
    folder_id: int, request: FolderName, db: AsyncSession = Depends(get_db)
) -> Folder:
    folder = await _get_folder(db, folder_id)
    folder.name = request.name
    await db.commit()
    return folder


@router.delete("/{folder_id}", status_code=204)
async def delete_folder(folder_id: int, db: AsyncSession = Depends(get_db)) -> None:
    """Delete a folder. Its chats go back to the list, in the place they had."""
    folder = await _get_folder(db, folder_id)
    await db.execute(
        update(Chat).where(Chat.folder_id == folder_id)
        .values(folder_id=None, updated_at=Chat.updated_at)
    )
    await db.delete(folder)
    await db.commit()
