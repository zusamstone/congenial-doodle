"""Hardware, engine and settings routes."""
import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

import compaction
import report
from database.db import get_db
from engine.runtime import EngineError, Wanted
from hub import fit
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
    return services.engine.state()


@router.post("/engine/install")
async def install_engine(
    request: Optional[InstallRequest] = None, services: Services = Depends(get_services)
) -> Dict[str, Any]:
    """Install llama.cpp, update it to the newest version, or change which build is used."""
    try:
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


def _describe(settings: AppSettings) -> Dict[str, Any]:
    # Also when it is turned off, so that it can be turned on.
    found = settings.model_copy(update={"lm_studio": True}).lm_studio_path()
    return {
        **settings.model_dump(exclude={"hf_token"}),
        "has_hf_token": bool(settings.hf_token or config_settings.HF_TOKEN),
        "hf_token_from_env": bool(not settings.hf_token and config_settings.HF_TOKEN),
        "models_path": str(settings.models_path()),
        "lm_studio_path": str(found) if found else None,
        "default_compact_prompt": compaction.DEFAULT_PROMPT,
    }


@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return _describe(await load_settings(db))


@router.patch("/settings")
async def update_settings(
    changes: Dict[str, Any], db: AsyncSession = Depends(get_db)
) -> Dict[str, Any]:
    try:
        settings = await save_settings(db, changes)
        await asyncio.to_thread(settings.models_path().mkdir, parents=True, exist_ok=True)
    except ValidationError as error:
        message = error.errors()[0]["msg"].removeprefix("Value error, ")
        raise HTTPException(422, message) from error
    except OSError as error:
        await save_settings(db, {"models_dir": None})
        raise HTTPException(422, f"That folder can't be used: {error.strerror}") from error
    return _describe(settings)
