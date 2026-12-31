"""
Installs llama.cpp.

The app uses the builds that the llama.cpp project publishes for each system, so
nobody needs a compiler. This module picks the build that suits the PC, checks its
checksum and unpacks it into the data folder.
"""
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Any,
    Callable,
    Collection,
    Dict,
    Iterator,
    List,
    Literal,
    Optional,
    Tuple,
    get_args,
)

import httpx
from loguru import logger

from utils.config import settings
from utils.hardware_detection import HardwareInfo
from utils.portable_paths import get_engine_dir, get_logs_dir

RELEASES_URL = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"
SERVER_NAME = "llama-server.exe" if sys.platform == "win32" else "llama-server"
Progress = Callable[[int, int], None]
# What the person wants models to run on, and the builds which that rules out.
Wanted = Literal["auto", "Vulkan", "CPU"]
_RULED_OUT: Dict[str, Tuple[str, ...]] = {
    "auto": (), "Vulkan": ("CUDA",), "CPU": ("CUDA", "Vulkan"),
}
CHECK_TIMEOUT = 120  # A virus scanner may read hundreds of megabytes on the first start
_DEVICE = re.compile(r"^\s+(\w+\d*): .+\(\d+ MiB", re.MULTILINE)
_OPTION = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]+)")
_CUDA_ERROR = re.compile(r"failed to initialize CUDA: (.+)")


class EngineError(Exception):
    """An engine problem, worded for the person using the app."""


@dataclass
class Build:
    """A published build, with the extra archives it needs."""

    tag: str
    backend: str
    assets: List[Dict[str, Any]]


def _cuda_asset(names: List[str], prefix: str, hardware: HardwareInfo) -> Optional[str]:
    """
    Pick the CUDA build for the graphics card, or None if no build supports it.

    CUDA 13 dropped cards older than Turing (compute capability 7.5), and CUDA 12.4
    predates the RTX 50 series (12.0).
    """
    capabilities = [g.compute_capability for g in hardware.gpus if g.compute_capability]
    if not hardware.cuda_version or not capabilities:
        return None
    oldest, newest, driver = min(capabilities), max(capabilities), hardware.cuda_version
    options = []
    for name in names:
        match = re.search(rf"{prefix}-cuda-(\d+)\.(\d+)-{hardware.arch}\.", name)
        if not match or name.startswith("cudart"):
            continue
        version = (int(match.group(1)), int(match.group(2)))
        # Within a major version, newer builds run on older drivers.
        if version[0] > driver[0]:
            continue
        if version[0] >= 13 and oldest < 7.5:
            continue
        if version < (12, 8) and newest >= 12:
            continue
        options.append((version, name))
    return max(options)[1] if options else None


def pick_assets(
    names: List[str], hardware: HardwareInfo, skip: Collection[str] = ()
) -> Optional[tuple[str, List[str]]]:
    """
    Choose a backend and its archives from a release's file names. `skip` has the
    backends that turned out not to work on this PC.
    """

    def find(pattern: str) -> Optional[str]:
        return next((name for name in names if re.search(pattern, name)), None)

    arch = hardware.arch
    if hardware.os == "Darwin":
        name = find(rf"^llama-.*-bin-macos-{arch}\.")
        return ("Metal" if arch == "arm64" else "CPU", [name]) if name else None

    prefix = "win" if hardware.os == "Windows" else "ubuntu"
    if "CUDA" not in skip and any(gpu.vendor == "NVIDIA" for gpu in hardware.gpus):
        cuda = _cuda_asset(names, prefix, hardware)
        if cuda:
            # Every system has its own runtime, so the system's name must match too.
            build = cuda[cuda.index(f"bin-{prefix}-cuda-") :]
            runtime = find(rf"^cudart-.*{re.escape(build)}$")
            # Without the runtime the build can't start, so fall through to Vulkan.
            if runtime:
                return "CUDA", [cuda, runtime]
    if "Vulkan" not in skip and hardware.gpus:
        vulkan = find(rf"^llama-.*-bin-{prefix}-vulkan-{arch}\.")
        if vulkan:
            return "Vulkan", [vulkan]
    cpu = find(rf"^llama-.*-bin-{prefix}(-cpu)?-{arch}\.")
    return ("CPU", [cpu]) if cpu else None


def pick_build(
    releases: List[Dict[str, Any]], hardware: HardwareInfo, skip: Collection[str] = ()
) -> Optional[Build]:
    """Choose from the newest release that has a build for this PC."""
    for release in releases:
        assets = {asset["name"]: asset for asset in release.get("assets", [])}
        choice = pick_assets(list(assets), hardware, skip)
        if choice:
            backend, names = choice
            return Build(release["tag_name"], backend, [assets[name] for name in names])
    return None


@contextmanager
def outside_the_app() -> Iterator[Dict[str, str]]:
    """
    Start other programs as if the app didn't start them, with this environment.

    The packaged app tells Windows to look for libraries in its own folder first, and
    programs that it starts inherit that. They would find the app's libraries, not theirs.
    """
    environment = dict(os.environ)
    bundle = getattr(sys, "_MEIPASS", None)
    if sys.platform != "win32" or bundle is None:
        yield environment
        return
    import ctypes

    environment["PATH"] = os.pathsep.join(
        folder for folder in environment.get("PATH", "").split(os.pathsep)
        if not folder.lower().startswith(bundle.lower())
    )
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        yield environment
    finally:
        ctypes.windll.kernel32.SetDllDirectoryW(bundle)


def find_devices(server: Path) -> Tuple[List[str], str]:
    """
    Ask an engine which graphics cards it can use. An engine that can't use any still
    runs, on the processor and without an error, so this is the only way to know.
    """
    try:
        with outside_the_app() as environment:
            result = subprocess.run(
                [str(server), "--list-devices"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=CHECK_TIMEOUT,
                cwd=server.parent, env=environment,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        output = result.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as error:
        output = str(error)
    devices = _DEVICE.findall(output)
    if not devices:
        output += _library_errors(server.parent)
    # Files are named after the engine's folder, so that each version keeps its answer.
    log = get_logs_dir() / f"devices-{server.parent.name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(output, encoding="utf-8")
    logger.info("{} can use: {}", server.parent.name, ", ".join(devices) or "no graphics card")
    return devices, output


def _library_errors(folder: Path) -> str:
    """
    Which of the engine's graphics libraries Windows can't load. The engine itself
    skips those without a word.
    """
    if sys.platform != "win32":
        return ""
    import ctypes
    from _ctypes import FreeLibrary

    names = ["nvcuda.dll", "vulkan-1.dll", "vcruntime140.dll", "vcruntime140_1.dll",
             "msvcp140.dll"]
    names += [str(path) for pattern in ("cudart*.dll", "cublas*.dll", "ggml-cuda*.dll",
              "ggml-vulkan*.dll") for path in sorted(folder.glob(pattern))]
    lines = ["", "Libraries:"]
    with outside_the_app():
        for name in names:
            try:
                # 8 makes Windows look for what a library needs in that library's folder.
                library = ctypes.WinDLL(name, winmode=8 if "\\" in name else 0)
                FreeLibrary(library._handle)
                lines.append(f"  {name}: loads")
            except OSError as error:
                lines.append(f"  {name}: {error}")
    return "\n".join(lines) + "\n"


def explain_no_devices(output: str) -> str:
    """Say why an engine can't use the graphics card, from what it printed."""
    if match := _CUDA_ERROR.search(output):
        return (
            f"NVIDIA's driver refused to start CUDA ({match.group(1).strip()}). "
            "Updating the driver often fixes this."
        )
    if "ggml-cuda" in output:
        return "The engine's CUDA part didn't start. Updating NVIDIA's driver may fix this."
    return "The engine didn't find a graphics card it can use."


def check(hardware: HardwareInfo) -> bool:
    """
    Whether the installed engine can use the graphics card. The answer is kept, so an
    engine is only asked once.
    """
    info = installed()
    if info is None or not hardware.gpus:
        return info is not None
    if "devices" not in info:
        info["devices"], output = find_devices(Path(info["server"]))
        info["problem"] = None if info["devices"] else explain_no_devices(output)
        _remember(info)
    return bool(info["devices"])


def has_option(name: str) -> bool:
    """
    Whether the installed engine knows a command-line option, such as "--moe-cache-fit".
    An engine stops at an option it doesn't know, so new ones are only used after this.
    The engine's list is kept, so it is only asked once.
    """
    info = installed()
    if info is None:
        return False
    if "options" not in info:
        info["options"] = find_options(Path(info["server"]))
        _remember(info)
    return name in info["options"]


def find_options(server: Path) -> List[str]:
    """Ask an engine for the options it knows. None when it can't be asked."""
    try:
        with outside_the_app() as environment:
            result = subprocess.run(
                [str(server), "--help"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=CHECK_TIMEOUT,
                cwd=server.parent, env=environment,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("Couldn't ask the engine for its options: {}", error)
        return []
    return sorted(set(_OPTION.findall(result.stdout.decode("utf-8", errors="replace"))))


def _remember(info: Dict[str, Any]) -> None:
    (get_engine_dir() / "current.json").write_text(json.dumps(info), encoding="utf-8")


def installed() -> Optional[Dict[str, Any]]:
    """The installed engine's version, backend, server path and devices, if it is usable."""
    try:
        info = json.loads((get_engine_dir() / "current.json").read_text(encoding="utf-8"))
        return info if Path(info["server"]).is_file() else None
    except (OSError, ValueError, KeyError):
        return None


def wanted() -> Wanted:
    """What the person chose to run models on."""
    chosen = (installed() or {}).get("wanted")
    return chosen if chosen in get_args(Wanted) else "auto"


def _extract(archive: Path, folder: Path) -> None:
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(folder)  # zipfile strips absolute and parent paths itself
    else:
        with tarfile.open(archive) as bundle:
            bundle.extractall(folder, filter="data")


def _unpack(archives: List[Path], folder: Path, name: str = SERVER_NAME) -> Path:
    """Unpack all archives and return the program. Libraries must sit next to it."""
    for archive in archives:
        _extract(archive, folder)
        archive.unlink()
    server = next(folder.rglob(name), None)
    if server is None:
        raise EngineError(f"The engine's download didn't contain {name}.")
    for library in [*folder.rglob("*.dll"), *folder.rglob("*.so*")]:
        if library.parent != server.parent:
            shutil.move(str(library), server.parent / library.name)
    server.chmod(0o755)
    return server


async def _download(
    client: httpx.AsyncClient, asset: Dict[str, Any], target: Path, report: Callable[[int], None]
) -> None:
    digest = hashlib.sha256()
    async with client.stream("GET", asset["browser_download_url"]) as response:
        response.raise_for_status()
        with target.open("wb") as handle:
            async for chunk in response.aiter_bytes(1024 * 1024):
                await asyncio.to_thread(handle.write, chunk)
                digest.update(chunk)
                report(len(chunk))
    expected = asset.get("digest") or ""
    if expected.startswith("sha256:") and digest.hexdigest() != expected[7:]:
        raise EngineError("The engine's download was damaged. Try again.")


async def install(
    hardware: HardwareInfo, progress: Progress, choice: Optional[Wanted] = None
) -> Dict[str, Any]:
    """
    Download the newest llama.cpp build for this PC and make it the current one. If a
    build can't use the graphics card after all, the next best one takes its place.
    Without a `choice` the earlier one stays.
    """
    choice = choice or wanted()
    skip: Collection[str] = _RULED_OUT[choice]
    problem: Optional[str] = None
    while True:
        info = await _install_build(hardware, progress, skip)
        info["wanted"] = choice
        if not hardware.gpus:
            break
        if choice == "CPU" and info["backend"] == "CPU":
            info["devices"], info["problem"] = [], None
            break
        server = Path(info["server"])
        info["devices"], output = await asyncio.to_thread(find_devices, server)
        if not info["devices"]:
            problem = problem or explain_no_devices(output)
        info["problem"] = problem
        if info["devices"] or info["backend"] not in ("CUDA", "Vulkan"):
            break
        skip = {*skip, info["backend"]}
    _remember(info)
    current = Path(info["server"])
    for old in get_engine_dir().iterdir():
        if old.is_dir() and old not in current.parents:
            shutil.rmtree(old, ignore_errors=True)
    return info


async def _install_build(
    hardware: HardwareInfo, progress: Progress, skip: Collection[str]
) -> Dict[str, Any]:
    """Download and unpack the best build that isn't skipped."""
    engine_dir = get_engine_dir()
    engine_dir.mkdir(parents=True, exist_ok=True)
    received = 0
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
            headers = {"Accept": "application/vnd.github+json"}
            if settings.GITHUB_TOKEN:
                headers["Authorization"] = f"Bearer {settings.GITHUB_TOKEN}"
            response = await client.get(RELEASES_URL, headers=headers)
            response.raise_for_status()
            build = pick_build(response.json(), hardware, skip)
            if build is None:
                raise EngineError("llama.cpp has no ready-made build for this PC.")
            total = sum(asset["size"] for asset in build.assets)

            def report(count: int) -> None:
                nonlocal received
                received += count
                progress(received, total)

            logger.info("Installing llama.cpp {} ({})", build.tag, build.backend)
            folder = engine_dir / f"{build.tag}-{build.backend.lower()}"
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()
            archives = []
            for asset in build.assets:
                archive = folder / asset["name"]
                await _download(client, asset, archive, report)
                archives.append(archive)
    except httpx.HTTPError as error:
        raise EngineError(
            "Couldn't download llama.cpp from GitHub. Check your internet connection."
        ) from error

    server = await asyncio.to_thread(_unpack, archives, folder)
    return {"version": build.tag, "backend": build.backend, "server": str(server)}
