"""The app's long-lived parts, shared by the API routes."""
import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Setting
from engine.server import Engine
from hub.downloads import DownloadManager
from hub.fit import DEFAULT_CONTEXT
from utils.hardware_detection import HardwareInfo, get_hardware_info
from utils.portable_paths import get_models_dir

_SETTINGS_KEY = "app"
_MODEL_PREFIX = "model:"


class AppSettings(BaseModel):
    """Preferences that the person can change in the app."""

    models_dir: Optional[str] = None
    context: int = Field(DEFAULT_CONTEXT, ge=512, le=1_048_576)
    system_prompt: str = Field("", max_length=50_000)
    temperature: float = Field(0.7, ge=0, le=2)
    top_p: float = Field(0.95, gt=0, le=1)
    compact: bool = True  # Whether long chats are shortened with a summary
    compact_share: float = Field(0.8, ge=0.3, le=0.95)
    compact_tokens: Optional[int] = Field(None, ge=512, le=1_048_576)  # In place of the share
    compact_prompt: str = Field("", max_length=10_000)  # Empty for the app's own
    other_apps: bool = False  # Whether other programs on this PC may use the loaded model

    @field_validator("models_dir")
    @classmethod
    def _absolute(cls, value: Optional[str]) -> Optional[str]:
        if not value or not value.strip():
            return None
        path = Path(value.strip().strip('"')).expanduser()
        if not path.is_absolute():
            raise ValueError("Enter the full path of the folder.")
        return str(path)

    def models_path(self) -> Path:
        return Path(self.models_dir) if self.models_dir else get_models_dir()


class ModelSettings(BaseModel):
    """What the person chose for one model. Anything left out is decided for them."""

    model_config = ConfigDict(extra="forbid")

    context: Optional[int] = Field(None, ge=512, le=1_048_576)
    gpu_layers: Optional[int] = Field(None, ge=0, le=10_000)
    temperature: Optional[float] = Field(None, ge=0, le=2)


async def load_model_settings(db: AsyncSession, model_id: str) -> ModelSettings:
    row = await db.get(Setting, _MODEL_PREFIX + model_id)
    return ModelSettings.model_validate(row.value) if row else ModelSettings()


async def all_model_settings(db: AsyncSession) -> Dict[str, ModelSettings]:
    rows = await db.scalars(select(Setting).where(Setting.key.startswith(_MODEL_PREFIX)))
    return {
        row.key.removeprefix(_MODEL_PREFIX): ModelSettings.model_validate(row.value)
        for row in rows
    }


async def save_model_settings(db: AsyncSession, model_id: str, chosen: ModelSettings) -> None:
    """Store what was chosen for a model. Nothing is kept when that is nothing."""
    values = chosen.model_dump(exclude_none=True)
    row = await db.get(Setting, _MODEL_PREFIX + model_id)
    if row and values:
        row.value = values
    elif row:
        await db.delete(row)
    elif values:
        db.add(Setting(key=_MODEL_PREFIX + model_id, value=values))
    await db.commit()


async def load_settings(db: AsyncSession) -> AppSettings:
    row = await db.get(Setting, _SETTINGS_KEY)
    return AppSettings.model_validate(row.value) if row else AppSettings()


async def save_settings(db: AsyncSession, changes: Dict[str, Any]) -> AppSettings:
    """Validate and store changed settings, keeping the rest."""
    current = (await load_settings(db)).model_dump()
    updated = AppSettings.model_validate({**current, **changes})
    row = await db.get(Setting, _SETTINGS_KEY)
    if row:
        row.value = updated.model_dump()
    else:
        db.add(Setting(key=_SETTINGS_KEY, value=updated.model_dump()))
    await db.commit()
    return updated


class Services:
    """Holds the engine, the downloads and the detected hardware."""

    def __init__(self) -> None:
        self.engine = Engine()
        self.downloads = DownloadManager()
        self._hardware: Optional["asyncio.Task[HardwareInfo]"] = None

    async def hardware(self, refresh: bool = False) -> HardwareInfo:
        """
        The PC's hardware, including how much graphics memory other apps use. That is
        only measured while no model is loaded, so that a model never counts itself.
        """
        idle = self.engine.status in ("idle", "error")
        if self._hardware is None or (refresh and idle and self._hardware.done()):
            self._hardware = asyncio.create_task(asyncio.to_thread(get_hardware_info))
        return await asyncio.shield(self._hardware)

    async def usable_hardware(self) -> HardwareInfo:
        """The hardware that models can really run on, for every estimate of what fits."""
        hardware = await self.hardware()
        return replace(hardware, gpus=[]) if self.engine.gpu_unusable() else hardware

    async def shutdown(self) -> None:
        await self.downloads.shutdown()
        await self.engine.unload()


services = Services()


def get_services() -> Services:
    """FastAPI dependency, so tests can replace the services."""
    return services
