"""Routes for the page about the local server. Its settings are in system.py."""
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException

from local_server import local_server
from server_log import server_log

router = APIRouter()


@router.get("/")
async def server_state() -> Dict[str, Any]:
    """Whether the server runs, and what it is asked right now."""
    return {
        "running": local_server.port is not None,
        "error": local_server.error,
        "current": [asked.to_dict() for asked in server_log.current.values()],
        "log_path": str(server_log.path),
        "log_size": server_log.size(),
    }


@router.get("/log")
async def read_log() -> List[Dict[str, Any]]:
    """The newest requests that were recorded, the newest first."""
    return await server_log.entries()


@router.delete("/log", status_code=204)
async def clear_log() -> None:
    """Delete everything that was recorded."""
    try:
        await server_log.clear()
    except OSError as error:
        raise HTTPException(409, f"Couldn't delete the log: {error.strerror}") from error
