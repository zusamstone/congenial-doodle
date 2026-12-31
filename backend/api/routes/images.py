"""Routes for connecting an image app that runs on this PC."""
import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

import image_apps
import image_models
from built_in_images import BuiltIn, open_app
from database.db import get_db
from image_apps import ComfyUI, ImageAppError
from image_prompts import DEFAULTS, Kind, Reads, Style, Wording, wording
from services import Services, get_services, load_settings, load_workflow, save_workflow

router = APIRouter()


class ImageAppState(BaseModel):
    """Whether pictures can be made right now, and with what."""

    connected: bool
    built_in: bool = False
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
    """Look whether the chosen image app is open, or the built-in one has a model."""
    chosen = await load_settings(db)
    settings = chosen.images
    workflow = await load_workflow(db)
    has_workflow = workflow is not None
    if settings.uses_built_in():
        if BuiltIn(services, chosen).chosen(settings) is None:
            return ImageAppState(connected=False, built_in=True, has_workflow=has_workflow)
    elif not settings.url:
        return ImageAppState(connected=False, has_workflow=has_workflow)
    try:
        app = await open_app(services, chosen)
        try:
            return ImageAppState(
                connected=True, name=app.name, note=services.image_note, models=await app.models(),
                takes_workflows=isinstance(app, ComfyUI), has_workflow=has_workflow,
                recipe=await app.recipe(settings), built_in=isinstance(app, BuiltIn),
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


@router.get("/built-in")
async def built_in(
    services: Services = Depends(get_services), db: AsyncSession = Depends(get_db)
) -> Dict[str, Any]:
    """The built-in generator: its engine, and the models that are there or can be."""
    settings = await load_settings(db)
    hardware = await services.image_hardware()
    places = settings.image_folders()

    def look() -> List[Dict[str, Any]]:
        return [
            *(image_models.to_dict(model, places, hardware) for model in image_models.CATALOG),
            *(image_models.own_to_dict(own, hardware) for own in image_models.own_models(places)),
        ]

    models = await asyncio.to_thread(look)
    model = await asyncio.to_thread(BuiltIn(services, settings).chosen, settings.images)
    return {
        "engine": services.image_engine.state(),
        "models": models,
        "recommended": image_models.recommend(models),
        "chosen": model.id if model else None,
        "folder": str(settings.image_folder() / image_models.OWN_FOLDER),
    }


@router.post("/built-in/set-up", status_code=202)
async def set_up(services: Services = Depends(get_services)) -> Dict[str, Any]:
    """Download the engine, if it isn't there."""
    services.image_engine.prepare_soon(await services.hardware())
    await asyncio.sleep(0)
    return services.image_engine.state()


@router.delete("/built-in/models/{model_id}", status_code=204)
async def delete_model(
    model_id: str, services: Services = Depends(get_services), db: AsyncSession = Depends(get_db)
) -> None:
    """Delete a model's files, except those that another image model needs."""
    model = image_models.find(model_id)
    if model is None:
        raise HTTPException(404, "There is no such image model.")
    if services.image_engine.process is not None:
        raise HTTPException(409, "Wait until the picture is done.")
    keep = services.downloads.unfinished(image_models.DOWNLOAD)
    try:
        await asyncio.to_thread(
            image_models.delete, model, (await load_settings(db)).image_folders(), keep
        )
    except OSError as error:
        raise HTTPException(409, f"The files couldn't be deleted: {error.strerror}") from error
