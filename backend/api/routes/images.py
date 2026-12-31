"""Routes for connecting an image app that runs on this PC."""
from contextlib import suppress
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

import image_apps
from database.db import get_db
from image_apps import ComfyUI, ImageApp, ImageAppError, ImageSettings, Separate
from image_prompts import DEFAULTS, Kind, Reads, Style, Wording, wording
from image_recipes import Numbers, Recipe, advice, differences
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
    recipe: Optional[Recipe] = None  # What is used now
    recommended: Optional[Recipe] = None
    family: Optional[str] = None  # Which models the recommendation is for, if it is known
    source: Optional[str] = None  # The page with it
    by_maker: bool = False  # Otherwise it is from ComfyUI's example
    samplers: List[str] = []
    schedulers: List[str] = []
    differences: List[str] = []  # Where the person's workflow is far from it
    lost: List[str] = []  # Files that this workflow loads and that are gone
    separate: List[Separate] = []  # Models that need more files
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
            return await _describe(app, settings, workflow, services.image_note)
        finally:
            await app.close()
    except ImageAppError as error:
        return ImageAppState(connected=False, problem=str(error), has_workflow=has_workflow)


async def _describe(
    app: ImageApp, settings: ImageSettings, workflow: Optional[Dict[str, Any]],
    note: Optional[str],
) -> ImageAppState:
    takes_workflows = isinstance(app, ComfyUI)
    own = workflow if takes_workflows else None
    reads = await app.reads(settings, own)
    advised = advice(reads.model, reads.kind)
    state = ImageAppState(
        connected=True, name=app.name, note=note, models=await app.models(),
        takes_workflows=takes_workflows, has_workflow=workflow is not None, reads=reads,
        family=advised.family, source=advised.source, by_maker=advised.by_maker,
    )
    if own is not None:
        state.differences = differences(own, reads.model, reads.kind)
        with suppress(ImageAppError):
            state.lost = await app.lost(own)
        return state
    state.recommended, state.recipe = await app.recipes(
        reads.model, reads.kind, settings.numbers.get(reads.model, Numbers())
    )
    with suppress(ImageAppError, AttributeError, KeyError, TypeError, IndexError):
        state.samplers, state.schedulers = await app.ways()
    with suppress(ImageAppError):
        state.separate = await app.separate()
    return state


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
