"""
AI Studio backend.

Serves the API and the built interface. Start the app with `launch.py`, or run this
file for development.
"""
import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from loguru import logger

from api.routes import chat, hub, models, system, system_prompts
from database.db import close_db, init_db
from engine.server import stop_leftover_server
from services import services
from utils.config import settings
from utils.portable_paths import ensure_data_directories, get_logs_dir

FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "dist"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Prepare storage on start, and stop the engine on exit."""
    ensure_data_directories()
    logger.add(
        get_logs_dir() / "ai_studio.log",
        rotation="10 MB", retention="7 days", level=settings.LOG_LEVEL, encoding="utf-8",
    )
    await init_db()
    await asyncio.to_thread(stop_leftover_server)
    detection = asyncio.create_task(services.hardware())
    logger.info("AI Studio {} is ready", settings.VERSION)
    yield
    detection.cancel()
    await services.shutdown()
    await close_db()


app = FastAPI(title="AI Studio API", version=settings.VERSION, lifespan=lifespan)


@app.middleware("http")
async def only_local(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """
    Refuse requests that a website makes through the person's browser. Without this,
    any page they visit could read chats or delete models on this PC.
    """
    host = urlparse(f"//{request.headers.get('host', '')}").hostname or ""
    origin = request.headers.get("origin")
    if host not in LOCAL_HOSTS or (
        origin is not None and (urlparse(origin).hostname or "") not in LOCAL_HOSTS
    ):
        return JSONResponse({"detail": "Only this PC can use AI Studio."}, status_code=403)
    return await call_next(request)


@app.exception_handler(Exception)
async def unexpected_error(_request: Request, error: Exception) -> JSONResponse:
    logger.opt(exception=error).error("Unhandled error")
    return JSONResponse(
        {"detail": "Something went wrong. Details are in data/logs/ai_studio.log."},
        status_code=500,
    )


@app.get("/health")
@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "app": "ai-studio", "version": settings.VERSION}


app.include_router(chat.router, prefix="/api/chat", tags=["chat"])
app.include_router(models.router, prefix="/api/models", tags=["models"])
app.include_router(hub.router, prefix="/api/hub", tags=["hub"])
app.include_router(system.router, prefix="/api/system", tags=["system"])
app.include_router(system_prompts.router, prefix="/api/system-prompts", tags=["system-prompts"])

if (FRONTEND / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
async def interface(path: str) -> FileResponse:
    """Serve the interface. Unknown paths get its start page, which does the routing."""
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    file = (FRONTEND / path).resolve()
    if path and file.is_relative_to(FRONTEND) and file.is_file():
        return FileResponse(file)
    index = FRONTEND / "index.html"
    if not index.is_file():
        raise HTTPException(503, "The interface isn't built. Run first-install.bat.")
    return FileResponse(index, headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn

    if sys.version_info < (3, 11):
        sys.exit("AI Studio needs Python 3.11 or newer.")
    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG)
