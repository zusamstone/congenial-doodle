"""Routes for connecting an image app that runs on this PC."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

import image_apps
from database.db import get_db
from image_apps import ComfyUI, ImageAppError
from image_prompts import DEFAULTS, Kind, Reads, Style, Wording, wording
from services import Services, get_services, load_settings, load_workflow, save_workflow

router = APIRouter()


class ImageAppState(BaseModel):
    """Whether pictures can be made right now, and with what."""

    connected: bool
    name: Optional[str] = None
    problem: Optional[str] = None
    note: Optional[str] = None  # What went wrong when it gave the graphics card back
    models: List[str] = []
    takes_workflows: bool = False
    has_workflow: bool = False
    recipe: Optional[image_apps.Recipe] = None
    reads: Optional[Reads] = None  # What the model that will be used understands


class Choices(BaseModel):
    """The instructions and styles as they are now, with the person's changes."""

    kinds: Dict[Kind, Wording]
    defaults: Dict[Kind, Wording]
    styles: List[Style]
    style: str  # The one that new chats begin with


@router.get("/")
async def state(
    services: Services = Depends(get_services), db: AsyncSession = Depends(get_db)
) -> ImageAppState:
    """Look whether the chosen image app is open."""
    settings = (await load_settings(db)).images
    workflow = await load_workflow(db)
    has_workflow = workflow is not None
    if not settings.url:
        return ImageAppState(connected=False, has_workflow=has_workflow)
    try:
        app = await image_apps.connect(settings.url)
        try:
            return ImageAppState(
                connected=True, name=app.name, note=services.image_note, models=await app.models(),
                takes_workflows=isinstance(app, ComfyUI), has_workflow=has_workflow,
                recipe=image_apps.recipe_for(await app.with_model(settings)),
                reads=await app.reads(settings, workflow if isinstance(app, ComfyUI) else None),
            )
        finally:
            await app.close()
    except ImageAppError as error:
        return ImageAppState(connected=False, problem=str(error), has_workflow=has_workflow)


@router.get("/choices")
async def choices(db: AsyncSession = Depends(get_db)) -> Choices:
    """What can be chosen and changed about descriptions, also while the image app is closed."""
    settings = (await load_settings(db)).images
    return Choices(
        kinds={kind: Wording(**wording(kind, settings.wordings)._asdict()) for kind in DEFAULTS},
        defaults={kind: Wording(**default._asdict()) for kind, default in DEFAULTS.items()},
        styles=settings.all_styles(), style=settings.style,
    )


@router.get("/find")
async def find() -> List[Dict[str, str]]:
    """The image apps that are open on this PC, at their usual addresses."""
    return await image_apps.find()


@router.post("/workflow")
async def take_workflow(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """Take over the workflow of the newest picture in ComfyUI."""
    settings = (await load_settings(db)).images
    if not settings.url:
        raise HTTPException(409, "Connect ComfyUI first.")
    try:
        app = await image_apps.connect(settings.url)
        try:
            if not isinstance(app, ComfyUI):
                raise HTTPException(409, "Only ComfyUI has workflows.")
            workflow = await app.last_workflow()
        finally:
            await app.close()
    except ImageAppError as error:
        raise HTTPException(502, str(error)) from error
    await save_workflow(db, workflow)
    return {"nodes": len(workflow)}


@router.delete("/workflow", status_code=204)
async def forget_workflow(db: AsyncSession = Depends(get_db)) -> None:
    await save_workflow(db, None)
