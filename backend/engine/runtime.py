"""
Installs llama.cpp.

The app uses the builds that the llama.cpp project publishes for each system, so
nobody needs a compiler. This module picks the build that suits the PC, checks its
checksum and unpacks it into the data folder.
"""
import asyncio
import hashlib
import json
import re
import shutil
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx
from loguru import logger

from utils.config import settings
from utils.hardware_detection import HardwareInfo
from utils.portable_paths import get_engine_dir

RELEASES_URL = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"
SERVER_NAME = "llama-server.exe" if sys.platform == "win32" else "llama-server"
Progress = Callable[[int, int], None]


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


def pick_assets(names: List[str], hardware: HardwareInfo) -> Optional[tuple[str, List[str]]]:
    """Choose a backend and its archives from a release's file names."""

    def find(pattern: str) -> Optional[str]:
        return next((name for name in names if re.search(pattern, name)), None)

    arch = hardware.arch
    if hardware.os == "Darwin":
        name = find(rf"^llama-.*-bin-macos-{arch}\.")
        return ("Metal" if arch == "arm64" else "CPU", [name]) if name else None

    prefix = "win" if hardware.os == "Windows" else "ubuntu"
    if any(gpu.vendor == "NVIDIA" for gpu in hardware.gpus):
        cuda = _cuda_asset(names, prefix, hardware)
        if cuda:
            version = re.search(r"cuda-[\d.]+-\w+?\.", cuda)
            runtime = find(rf"^cudart-.*{re.escape(version.group())}") if version else None
            # Without the runtime the build can't start, so fall through to Vulkan.
            if runtime:
                return "CUDA", [cuda, runtime]
    if hardware.gpus:
        vulkan = find(rf"^llama-.*-bin-{prefix}-vulkan-{arch}\.")
        if vulkan:
            return "Vulkan", [vulkan]
    cpu = find(rf"^llama-.*-bin-{prefix}(-cpu)?-{arch}\.")
    return ("CPU", [cpu]) if cpu else None


def pick_build(releases: List[Dict[str, Any]], hardware: HardwareInfo) -> Optional[Build]:
    """Choose from the newest release that has a build for this PC."""
    for release in releases:
        assets = {asset["name"]: asset for asset in release.get("assets", [])}
        choice = pick_assets(list(assets), hardware)
        if choice:
            backend, names = choice
            return Build(release["tag_name"], backend, [assets[name] for name in names])
    return None


def installed() -> Optional[Dict[str, str]]:
    """The installed engine's version, backend and server path, if it is usable."""
    try:
        info = json.loads((get_engine_dir() / "current.json").read_text(encoding="utf-8"))
        return info if Path(info["server"]).is_file() else None
    except (OSError, ValueError, KeyError):
        return None


def _extract(archive: Path, folder: Path) -> None:
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(folder)  # zipfile strips absolute and parent paths itself
    else:
        with tarfile.open(archive) as bundle:
            bundle.extractall(folder, filter="data")


def _unpack(archives: List[Path], folder: Path) -> Path:
    """Unpack all archives and return the server. Libraries must sit next to it."""
    for archive in archives:
        _extract(archive, folder)
        archive.unlink()
    server = next(folder.rglob(SERVER_NAME), None)
    if server is None:
        raise EngineError("The llama.cpp download didn't contain its server.")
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
        raise EngineError("The llama.cpp download was damaged. Try again.")


async def install(hardware: HardwareInfo, progress: Progress) -> Dict[str, str]:
    """Download the newest llama.cpp build for this PC and make it the current one."""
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
            build = pick_build(response.json(), hardware)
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
    info = {"version": build.tag, "backend": build.backend, "server": str(server)}
    (engine_dir / "current.json").write_text(json.dumps(info), encoding="utf-8")
    for old in engine_dir.iterdir():
        if old.is_dir() and old != folder:
            shutil.rmtree(old, ignore_errors=True)
    return info
