"""
Installs stable-diffusion.cpp, the engine of the built-in image generator.

Like llama.cpp, it comes as builds that the project publishes for each system. Several new
versions appear every day, and their options change. So the app uses one version that was
tried with it, and a new version comes with an update of the app.
"""
import asyncio
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Tuple

import httpx
import psutil
from loguru import logger

from engine import runtime
from engine.runtime import EngineError
from utils.config import settings
from utils.hardware_detection import HardwareInfo
from utils.portable_paths import get_image_engine_dir, get_logs_dir

# To move to a newer version, read what changed about the options in `built_in_images.py`,
# and make a picture with every model of `image_models.py`.
TAG = "master-1352-400a530"
RELEASE_URL = f"https://api.github.com/repos/leejet/stable-diffusion.cpp/releases/tags/{TAG}"
PROGRAM = "sd-cli.exe" if sys.platform == "win32" else "sd-cli"
_DEVICE = re.compile(r"^((?:CUDA|Vulkan|Metal|MTL)\w*)\t(.+)$", re.MULTILINE)


def pick_assets(
    names: List[str], hardware: HardwareInfo, skip: Collection[str] = ()
) -> Optional[Tuple[str, List[str]]]:
    """Choose a backend and its archives from the release's file names, as for llama.cpp."""

    def find(pattern: str) -> Optional[str]:
        return next((name for name in names if re.search(pattern, name)), None)

    if hardware.os == "Darwin":
        name = find(r"^sd-.*-bin-Darwin-.*\.zip$")
        return ("Metal" if hardware.arch == "arm64" else "CPU", [name]) if name else None
    if hardware.arch != "x64":
        return None
    windows = hardware.os == "Windows"
    # The build for Linux with CUDA needs links that Python can't unpack. Vulkan does as well.
    if windows and "CUDA" not in skip and _has_cuda(hardware):
        cuda, libraries = find(r"-bin-win-cuda12-x64\.zip$"), find(r"^cudart-.*-win-cu12-x64\.zip$")
        if cuda and libraries:
            return "CUDA", [cuda, libraries]
    if "Vulkan" not in skip and hardware.gpus:
        vulkan = find(
            r"-bin-win-vulkan-x64\.zip$" if windows else r"-bin-Linux-.*-x86_64-vulkan\.zip$"
        )
        if vulkan:
            return "Vulkan", [vulkan]
    cpu = find(r"-bin-win-cpu-x64\.zip$" if windows else r"-bin-Linux-.*-x86_64\.zip$")
    return ("CPU", [cpu]) if cpu else None


def _has_cuda(hardware: HardwareInfo) -> bool:
    """The build has code for cards from the GTX 10 series on, and needs CUDA 12 or newer."""
    capabilities = [gpu.compute_capability for gpu in hardware.gpus if gpu.compute_capability]
    return bool(
        hardware.cuda_version and hardware.cuda_version[0] >= 12
        and capabilities and min(capabilities) >= 6.1
    )


def installed() -> Optional[Dict[str, Any]]:
    """The engine that is ready for use, or None if this version of the app needs another."""
    try:
        info = json.loads((get_image_engine_dir() / "current.json").read_text(encoding="utf-8"))
        fits = info["version"] == TAG and info["wanted"] == runtime.wanted()
        return info if fits and Path(info["program"]).is_file() else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def find_devices(program: Path) -> List[str]:
    """
    The graphics cards that the engine can use. Without any it still runs, on the processor
    and without an error.
    """
    try:
        with runtime.outside_the_app() as environment:
            result = subprocess.run(
                [str(program), "--list-devices"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=runtime.CHECK_TIMEOUT, cwd=program.parent, env=environment,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        output = result.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
        code = result.returncode
    except (OSError, subprocess.SubprocessError) as error:
        output, code = str(error), 1
    log = get_logs_dir() / "image-engine-devices.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(output, encoding="utf-8")
    if code:
        raise EngineError(f"The image engine doesn't start on this PC. Details are in {log}.")
    devices = [name for name, _ in _DEVICE.findall(output)]
    logger.info("The image engine can use: {}", ", ".join(devices) or "no graphics card")
    return devices


async def install(hardware: HardwareInfo, progress: runtime.Progress) -> Dict[str, Any]:
    """
    Download the build that suits this PC. If it can't use the graphics card after all, the
    next best one takes its place. It runs on what the person chose for chat models.
    """
    wanted = runtime.wanted()
    skip: Collection[str] = runtime._RULED_OUT[wanted]
    while True:
        backend, program = await _install_build(hardware, progress, skip)
        failed: Optional[EngineError] = None
        devices: List[str] = []
        try:
            devices = await asyncio.to_thread(find_devices, program)
        except EngineError as error:
            failed = error
        if failed is None and (devices or backend not in ("CUDA", "Vulkan")):
            break
        if backend not in ("CUDA", "Vulkan"):
            raise failed or EngineError("The image engine doesn't start on this PC.")
        logger.warning("The {} build of the image engine can't use the graphics card", backend)
        skip = {*skip, backend}
    info = {
        "version": TAG, "backend": backend, "program": str(program), "devices": devices,
        "wanted": wanted,
    }
    root = get_image_engine_dir()
    (root / "current.json").write_text(json.dumps(info), encoding="utf-8")
    for old in root.iterdir():
        if old.is_dir() and old not in program.parents:
            shutil.rmtree(old, ignore_errors=True)
    return info


async def _install_build(
    hardware: HardwareInfo, progress: runtime.Progress, skip: Collection[str]
) -> Tuple[str, Path]:
    root = get_image_engine_dir()
    root.mkdir(parents=True, exist_ok=True)
    received = 0
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
            headers = {"Accept": "application/vnd.github+json"}
            if settings.GITHUB_TOKEN:
                headers["Authorization"] = f"Bearer {settings.GITHUB_TOKEN}"
            response = await client.get(RELEASE_URL, headers=headers)
            response.raise_for_status()
            assets = {asset["name"]: asset for asset in response.json().get("assets", [])}
            choice = pick_assets(list(assets), hardware, skip)
            if choice is None:
                raise EngineError("The image engine has no ready-made build for this PC.")
            backend, names = choice
            total = sum(assets[name]["size"] for name in names)

            def report(count: int) -> None:
                nonlocal received
                received += count
                progress(received, total)

            logger.info("Installing stable-diffusion.cpp {} ({})", TAG, backend)
            folder = root / f"{TAG}-{backend.lower()}"
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()
            archives = []
            for name in names:
                archive = folder / name
                await runtime._download(client, assets[name], archive, report)
                archives.append(archive)
    except httpx.HTTPError as error:
        raise EngineError(
            "Couldn't download the image engine from GitHub. Check your internet connection."
        ) from error
    return backend, await asyncio.to_thread(runtime._unpack, archives, folder, PROGRAM)


def stop_leftover() -> None:
    """Stop an engine that a crash left running, since it still holds graphics memory."""
    pid_file = get_image_engine_dir() / "running.pid"
    try:
        process = psutil.Process(int(pid_file.read_text()))
        if process.name().lower().startswith("sd-cli"):
            logger.warning("Stopping an image engine left over from last time")
            process.kill()
    except (OSError, ValueError, psutil.Error):
        pass
    pid_file.unlink(missing_ok=True)
    for left in get_image_engine_dir().glob("job-*"):
        shutil.rmtree(left, ignore_errors=True)


class ImageEngine:
    """Sets the engine up, and knows the one program that is making a picture."""

    def __init__(self) -> None:
        self.status = "idle"  # idle, installing or error
        self.error: Optional[str] = None
        self.received = 0
        self.total = 0
        self.process: Optional["subprocess.Popen[bytes]"] = None
        self._lock = asyncio.Lock()
        self._setup: Optional["asyncio.Task[None]"] = None

    def state(self) -> Dict[str, Any]:
        info = installed()
        return {
            "status": self.status, "error": self.error,
            "received": self.received, "total": self.total,
            "installed": info is not None, "backend": info["backend"] if info else None,
        }

    def prepare_soon(self, hardware: HardwareInfo) -> None:
        """Set the engine up in the background. `state` says how that goes."""

        async def setup() -> None:
            try:
                await self.prepare(hardware)
            except EngineError as error:
                logger.warning("Couldn't set up the image engine: {}", error)

        if self._setup is None or self._setup.done():
            self._setup = asyncio.create_task(setup())

    async def prepare(self, hardware: HardwareInfo) -> Dict[str, Any]:
        """The engine, which is downloaded first if it isn't there."""
        async with self._lock:
            if info := installed():
                self.status, self.error = "idle", None
                return info
            self.status, self.error, self.received, self.total = "installing", None, 0, 0

            def progress(received: int, total: int) -> None:
                self.received, self.total = received, total

            try:
                info = await install(hardware, progress)
            except (EngineError, OSError) as error:
                self.status = "error"
                self.error = (
                    str(error) if isinstance(error, EngineError)
                    else f"Couldn't install the image engine: {error}"
                )
                raise EngineError(self.error) from error
            except BaseException:
                self.status = "idle"
                raise
            self.status = "idle"
            return info

    async def start(self, command: List[str], log_path: Path) -> "subprocess.Popen[bytes]":
        """Start the program. What it prints goes to the log."""
        log_path.parent.mkdir(parents=True, exist_ok=True)

        def begin() -> "subprocess.Popen[bytes]":
            with log_path.open("wb") as log, runtime.outside_the_app() as environment:
                return subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    cwd=Path(command[0]).parent, env=environment,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )

        try:
            # Not in a thread, or cancelling would lose track of the program.
            self.process = begin()
        except OSError as error:
            raise EngineError(f"The image engine couldn't start: {error}") from error
        (get_image_engine_dir() / "running.pid").write_text(str(self.process.pid))
        return self.process

    async def stop(self) -> None:
        """End the program, which gives all its memory back."""
        process, self.process = self.process, None
        if process is not None:
            if process.poll() is None:
                process.kill()  # It has nothing to save
            await asyncio.to_thread(process.wait)
            (get_image_engine_dir() / "running.pid").unlink(missing_ok=True)

    async def shutdown(self) -> None:
        if self._setup:
            self._setup.cancel()
        await self.stop()
