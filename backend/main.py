"""
Congenial Doodle backend.

Serves the API and the built interface. Start the app with `launch.py`, or run this
file for development.
"""
import asyncio
import sys
from contextlib import asynccontextmanager
from typing import AsyncIterator
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from sqlalchemy.exc import OperationalError
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from api.routes import (
    chat,
    files,
    folders,
    hub,
    images,
    models,
    other_apps,
    pictures,
    server,
    system,
    system_prompts,
    workspaces,
)
from database.db import async_session_maker, close_db, init_db, why_not_saved
from engine import image_runtime
from engine.server import stop_leftover_server
from local_server import local_server
from server_log import Watched, server_log
from services import load_settings, services
from utils.config import settings
from utils.portable_paths import ensure_data_directories, get_interface_dir, get_logs_dir
from utils.safe_paths import inside

FRONTEND = get_interface_dir()
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Prepare storage on start, and stop the engine on exit."""
    ensure_data_directories()
    logger.add(
        get_logs_dir() / "congenial-doodle.log",
        rotation="10 MB", retention="7 days", level=settings.LOG_LEVEL, encoding="utf-8",
    )
    await init_db()
    await asyncio.to_thread(stop_leftover_server)
    await asyncio.to_thread(image_runtime.stop_leftover)
    async with async_session_maker() as db:
        chosen = await load_settings(db)
    server_log.record = chosen.server_log
    await local_server.start_with_app(chosen)
    detection = asyncio.create_task(services.hardware())
    logger.info("Congenial Doodle {} is ready", settings.VERSION)
    idle = asyncio.create_task(services.unload_when_idle())
    yield
    await local_server.stop()
    idle.cancel()
    detection.cancel()
    await services.shutdown()
    await close_db()


app = FastAPI(title="Congenial Doodle API", version=settings.VERSION, lifespan=lifespan)


class OnlyLocal:
    """
    Refuses requests that a website makes through the person's browser. Without this,
    any page they visit could read chats or delete models on this PC.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            try:
                parsed_host = urlparse(f"//{headers.get('host', '')}")
                host = parsed_host.hostname or ""
                default_scheme = scope.get("scheme", "http")
                host_port = parsed_host.port or (443 if default_scheme == "https" else 80)
            except ValueError:
                refusal = JSONResponse({"detail": "Only this PC can use Congenial Doodle."}, 403)
                await refusal(scope, receive, send)
                return
            fetch_site = headers.get("sec-fetch-site")
            # A page on another site or another local port must not call the API.
            from_elsewhere = (
                fetch_site not in (None, "same-origin", "none")
                and scope["path"].startswith(("/api/", "/v1/"))
            )
            origin = headers.get("origin")
            bad_origin = False
            if origin is not None:
                try:
                    parsed_origin = urlparse(origin)
                    origin_port = parsed_origin.port or (
                        443 if parsed_origin.scheme == "https" else 80
                    )
                    bad_origin = (
                        parsed_origin.scheme not in ("http", "https")
                        or (parsed_origin.hostname or "") not in LOCAL_HOSTS
                        or origin_port != host_port
                    )
                except ValueError:
                    bad_origin = True
            if host not in LOCAL_HOSTS or from_elsewhere or bad_origin:
                refusal = JSONResponse({"detail": "Only this PC can use Congenial Doodle."}, 403)
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(OnlyLocal)
# Outside of the other, so that the person also sees which apps were refused.
app.add_middleware(Watched, is_on=lambda: local_server.on)


@app.exception_handler(OperationalError)
async def storage_error(_request: Request, error: OperationalError) -> JSONResponse:
    logger.opt(exception=error).error("The database failed")
    return JSONResponse({"detail": why_not_saved(error)}, status_code=507)


@app.exception_handler(Exception)
async def unexpected_error(_request: Request, error: Exception) -> JSONResponse:
    logger.opt(exception=error).error("Unhandled error")
    return JSONResponse(
        {"detail": f"Something went wrong. Details are in {get_logs_dir()}."},
        status_code=500,
    )


@app.get("/health")
@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "app": "congenial-doodle", "version": settings.VERSION}


app.include_router(chat.router, prefix="/api/chat", tags=["chat"])
app.include_router(pictures.router, prefix="/api/chat", tags=["chat"])
app.include_router(images.router, prefix="/api/images", tags=["images"])
app.include_router(workspaces.router, prefix="/api/workspaces", tags=["workspaces"])
app.include_router(models.router, prefix="/api/models", tags=["models"])
app.include_router(hub.router, prefix="/api/hub", tags=["hub"])
app.include_router(files.router, prefix="/api/files", tags=["files"])
app.include_router(system.router, prefix="/api/system", tags=["system"])
app.include_router(other_apps.router, prefix="/v1", tags=["other apps"])
app.include_router(server.router, prefix="/api/server", tags=["server"])
app.include_router(folders.router, prefix="/api/folders", tags=["folders"])
app.include_router(system_prompts.router, prefix="/api/system-prompts", tags=["system-prompts"])

# The port for other apps has only their routes, so nothing there reaches chats or settings.
for_other_apps = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
for_other_apps.include_router(other_apps.router, prefix="/v1")
for_other_apps.add_middleware(OnlyLocal)
for_other_apps.add_middleware(Watched, is_on=lambda: local_server.on)
for_other_apps.add_exception_handler(OperationalError, storage_error)  # type: ignore[arg-type]
for_other_apps.add_exception_handler(Exception, unexpected_error)
local_server.app = for_other_apps

if (FRONTEND / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
async def interface(path: str) -> FileResponse:
    """Serve the interface. Unknown paths get its start page, which does the routing."""
    if path.startswith(("api/", "v1/")):
        raise HTTPException(404, "Not found")
    file = inside(FRONTEND, path)
    if file and file.is_file():
        return FileResponse(file)
    index = FRONTEND / "index.html"
    if not index.is_file():
        raise HTTPException(503, "The interface isn't built. Run npm run build.")
    return FileResponse(index, headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn

    if sys.version_info < (3, 11):
        sys.exit("Congenial Doodle needs Python 3.11 or newer.")
    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG)
