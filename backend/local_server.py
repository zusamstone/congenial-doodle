"""
The address where other apps on this PC find the models. It is a port of its own that
stays the same, because the app's own port can differ, and that would break every app that
was set up with it. Starting and stopping really opens and closes this port.
"""
import asyncio
import contextlib
import socket
import sys
from typing import TYPE_CHECKING, Iterator, Optional

import uvicorn
from loguru import logger
from starlette.types import ASGIApp

if TYPE_CHECKING:
    from services import AppSettings

HOST = "127.0.0.1"  # Never anything else: only this PC may use the models


class PortTakenError(Exception):
    """The port can't be used."""


class _Listener(uvicorn.Server):
    """A second server in the app's own event loop, which handles Ctrl+C itself."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def _open(port: int) -> socket.socket:
    listener = socket.socket()
    if sys.platform == "win32":
        # Without this, another program could open the same port and get the requests.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((HOST, port))
        # Else a port that is taken only shows when it is too late to say so.
        listener.listen(128)
    except OSError as error:
        listener.close()
        raise PortTakenError(
            f"Port {port} is used by another program, or by the app itself. Choose another port."
        ) from error
    return listener


class LocalServer:
    """Starts and stops the port for other apps."""

    def __init__(self) -> None:
        self.app: Optional[ASGIApp] = None  # Set by main.py
        self.on = False  # Whether the person wants it to run
        self.port: Optional[int] = None  # While it runs
        self.error: Optional[str] = None
        self._server: Optional[_Listener] = None
        self._task: Optional["asyncio.Task[None]"] = None
        self._lock = asyncio.Lock()

    async def apply(self, settings: "AppSettings") -> None:
        """Run or stop as the settings say. If the port is taken, nothing changes."""
        async with self._lock:
            if not settings.other_apps:
                await self._close()
                self.on, self.error = False, None
            elif self.port != settings.server_port:
                listener = _open(settings.server_port)
                await self._close()
                await self._serve(listener, settings.server_port)
                self.on, self.error = True, None

    async def start_with_app(self, settings: "AppSettings") -> None:
        """Like apply, but a taken port doesn't keep the app from starting."""
        try:
            await self.apply(settings)
        except PortTakenError as error:
            logger.warning("The local server didn't start: {}", error)
            self.on, self.error = True, str(error)

    async def _serve(self, listener: socket.socket, port: int) -> None:
        assert self.app is not None
        config = uvicorn.Config(
            self.app, log_config=None, log_level="warning", lifespan="off",
            # How long an answer may go on after the person stops the server.
            timeout_graceful_shutdown=1,
        )
        self._server = _Listener(config)
        self._task = asyncio.create_task(self._server.serve(sockets=[listener]))
        while not self._server.started and not self._task.done():  # noqa: ASYNC110
            await asyncio.sleep(0.01)  # uvicorn has no event for this
        self.port = port
        logger.info("The local server is on port {}", port)

    async def _close(self) -> None:
        server, task = self._server, self._task
        self._server = self._task = self.port = None
        if server and task:
            server.should_exit = True
            await asyncio.wait([task])
            logger.info("The local server stopped")

    async def stop(self) -> None:
        """Close the port when the app quits."""
        async with self._lock:
            await self._close()


local_server = LocalServer()
