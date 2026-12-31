"""Hardware, engine and settings routes."""
import asyncio
import shutil
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

import compaction
import report
from database.db import get_db
from engine import outside
from engine.runtime import EngineError, Wanted
from hub import client, fit
from local_server import PortTakenError, local_server
from server_log import server_log
from services import AppSettings, Services, get_services, load_settings, save_settings
from utils.config import settings as config_settings

router = APIRouter()


class InstallRequest(BaseModel):
    wanted: Optional[Wanted] = None  # None keeps what was chosen before


@router.get("/hardware")
async def hardware(
    services: Services = Depends(get_services), db: AsyncSession = Depends(get_db)
) -> Dict[str, Any]:
    """The PC's hardware, and the model sizes that suit it."""
    info = await services.hardware(refresh=True)
    context = (await load_settings(db)).context
    usable = await services.usable_hardware()
    return {
        **info.to_dict(),
        "gpu_unusable": services.engine.gpu_unusable(),
        "guidance": fit.guidance(usable, context),
    }


@router.get("/engine")
async def engine_state(services: Services = Depends(get_services)) -> Dict[str, Any]:
    """What the engine is doing, and which model is loaded."""
    return {**services.engine.state(), **services.card.state()}


@router.post("/card/stop", status_code=204)
async def stop_other_use(services: Services = Depends(get_services)) -> None:
    """Stop another app or a job that is using the graphics card, so that a chat can go on."""
    services.card.stop()


@router.post("/engine/install")
async def install_engine(
    request: Optional[InstallRequest] = None, services: Services = Depends(get_services)
) -> Dict[str, Any]:
    """Install llama.cpp, update it to the newest version, or change which build is used."""
    try:
        async with services.card.turn_for_change("Setting up the engine"):
            await services.engine.install(
                await services.hardware(), request.wanted if request else None
            )
    except EngineError as error:
        raise HTTPException(502, str(error)) from error
    return services.engine.state()


@router.post("/report")
async def write_report(services: Services = Depends(get_services)) -> Dict[str, str]:
    """How models run on this PC, as text. Measures the speed of the loaded model."""
    return {"text": await report.write(services)}


def _describe_folders(settings: AppSettings) -> List[Dict[str, Any]]:
    """The folders with models that the app may change, the main one first."""
    described = []
    for number, folder in enumerate(settings.own_folders()):
        free: Optional[int] = None
        try:
            free = shutil.disk_usage(folder).free
        except OSError:
            pass  # Such as a drive that isn't connected
        described.append({
            "path": str(folder),
            "main": number == 0,
            "downloads": folder == settings.download_path(),
            "found": free is not None,
            "free": free,
        })
    return described


def _check_folders(before: AppSettings, after: AppSettings, asked: Dict[str, Any]) -> None:
    """Refuse folders that can't be used, before anything is stored."""
    if "models_dir" in asked:
        try:
            after.models_path().mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise HTTPException(422, f"That folder can't be used: {error.strerror}") from error
    if len(after.model_folders) < len(asked.get("model_folders") or []):
        raise HTTPException(422, "The app looks in that folder already.")
    kept = [folder for folder in after.model_folders if folder in before.model_folders]
    for folder in after.model_folders:
        if folder not in kept:
            problem = after.model_copy(update={"model_folders": kept}).refuse_folder(folder)
            if problem:
                raise HTTPException(422, problem)


def _describe(settings: AppSettings) -> Dict[str, Any]:
    # Also when it is turned off, so that it can be turned on.
    found = settings.model_copy(update={"lm_studio": True}).lm_studio_path()
    return {
        **settings.model_dump(exclude={"hf_token", "outside_key"}),
        "has_outside_key": bool(settings.outside_key),
        # Every engine that can be chosen, with what it lets the app do.
        "outside_engines": {name: kind.describe() for name, kind in outside.KINDS.items()},
        "has_hf_token": bool(settings.hf_token or config_settings.HF_TOKEN),
        "hf_token_from_env": bool(not settings.hf_token and config_settings.HF_TOKEN),
        "models_path": str(settings.models_path()),
        "folders": _describe_folders(settings),
        "lm_studio_path": str(found) if found else None,
        "default_compact_prompt": compaction.DEFAULT_PROMPT,
    }


class EngineCheck(BaseModel):
    engine: Literal["ollama", "lm_studio", "strata", "basalt", "basalt_ada", "other"]
    address: str = Field("", max_length=200)
    key: Optional[str] = Field(None, max_length=500)  # None for the one that is saved


@router.post("/outside-engine/check")
async def check_outside_engine(
    asked: EngineCheck, db: AsyncSession = Depends(get_db)
) -> Dict[str, Any]:
    """Whether an engine answers at an address on this PC, and which models it has."""
    saved = await load_settings(db)
    try:
        address = outside.local_address(asked.address or outside.KINDS[asked.engine].address)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    key = saved.outside_key if asked.key is None else asked.key.strip()
    try:
        names = await outside.models(outside.Place(asked.engine, address, key))
    except EngineError as error:
        return {"address": address, "found": False, "models": [], "problem": str(error)}
    return {"address": address, "found": True, "models": names, "problem": None}


@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return await asyncio.to_thread(_describe, await load_settings(db))


@router.patch("/settings")
async def update_settings(
    changes: Dict[str, Any], db: AsyncSession = Depends(get_db),
    services: Services = Depends(get_services),
) -> Dict[str, Any]:
    try:
        before = await load_settings(db)
        after = AppSettings.model_validate({**before.model_dump(), **changes})
        if after.outside_place() != before.outside_place() and services.engine.state()["outside"]:
            # The model in use is in the engine that the person just left.
            async with services.card.turn_for_change("Changing the engine"):
                await services.engine.unload()
        await asyncio.to_thread(_check_folders, before, after, changes)
        if after.hf_token and after.hf_token != before.hf_token:
            await client.check_token(after.hf_token)
        if {"other_apps", "server_port"} & changes.keys():
            await local_server.apply(after)
        settings = await save_settings(db, changes)
        server_log.record = settings.server_log
    except PortTakenError as error:
        raise HTTPException(409, str(error)) from error
    except client.HubError as error:
        raise HTTPException(422, str(error)) from error
    except ValidationError as error:
        message = error.errors()[0]["msg"].removeprefix("Value error, ")
        raise HTTPException(422, message) from error
    return await asyncio.to_thread(_describe, settings)
