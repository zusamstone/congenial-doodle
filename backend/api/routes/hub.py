"""Model search and download routes."""
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from database.db import get_db
from hub import client
from hub.downloads import DownloadError
from services import Services, get_services, load_settings

router = APIRouter()

Sort = Literal["trending", "downloads", "likes", "updated", "created"]


class DownloadRequest(BaseModel):
    repo_id: str
    variant: str


@router.get("/search")
async def search(
    q: str = Query("", max_length=200),
    sort: Sort = "trending",
    cursor: Optional[str] = Query(None, max_length=2000),
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Search Hugging Face for models the engine can run."""
    try:
        context = (await load_settings(db)).context
        hardware = await services.usable_hardware()
        return await client.search(hardware, q, sort, cursor, context=context)
    except client.HubError as error:
        raise HTTPException(502, str(error)) from error


@router.get("/models/{repo_id:path}")
async def details(
    repo_id: str,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """One model, its versions, and which version suits this PC."""
    try:
        context = (await load_settings(db)).context
        return await client.details(repo_id, await services.usable_hardware(), context)
    except client.HubError as error:
        raise HTTPException(502, str(error)) from error


@router.get("/downloads")
async def list_downloads(services: Services = Depends(get_services)) -> List[Dict[str, Any]]:
    return services.downloads.list()


@router.post("/downloads", status_code=202)
async def start_download(
    request: DownloadRequest,
    services: Services = Depends(get_services),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Download one version of a model."""
    try:
        # Look the files up again rather than trusting the request for them.
        model = await client.details(request.repo_id, await services.usable_hardware())
        variant = next((v for v in model["variants"] if v["name"] == request.variant), None)
        if variant is None:
            raise HTTPException(404, "That version doesn't exist.")
        root = (await load_settings(db)).models_path()
        return services.downloads.start(
            request.repo_id, request.variant, variant["files"], root
        ).to_dict()
    except (client.HubError, DownloadError) as error:
        raise HTTPException(502, str(error)) from error


@router.post("/downloads/{download_id}/pause", status_code=204)
async def pause_download(download_id: str, services: Services = Depends(get_services)) -> None:
    """Stop a download, to continue it later."""
    if not await services.downloads.pause(download_id):
        raise HTTPException(404, "Download not found")


@router.delete("/downloads/{download_id}", status_code=204)
async def remove_download(download_id: str, services: Services = Depends(get_services)) -> None:
    """Clear a finished download, or give up on one and delete what is there of it."""
    if not await services.downloads.remove(download_id):
        raise HTTPException(404, "Download not found")
