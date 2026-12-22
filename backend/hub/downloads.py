"""Downloads models from Hugging Face, with progress, resume and checksum checks."""
import asyncio
import hashlib
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from loguru import logger

from hub import client
from utils.config import settings_file
from utils.safe_paths import inside

CHUNK = 1024 * 1024
MAX_ATTEMPTS = 6
ACTIVE = ("queued", "downloading", "verifying")


class DownloadError(Exception):
    """A download problem that trying again won't fix."""


def safe_target(root: Path, repo_id: str, file_path: str) -> Path:
    """Build the path to save a file at, refusing any path outside the models folder."""
    target = inside(root, f"{repo_id}/{file_path}")
    # The second check is about a file path that would be the root of a drive by itself.
    if target is None or inside(root, file_path) is None:
        raise DownloadError("The file has an unsafe name.")
    return target


@dataclass
class Download:
    """One model version being downloaded."""

    repo_id: str
    variant: str
    files: List[Dict[str, Any]]
    root: Path
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = "queued"
    error: Optional[str] = None
    received: int = 0
    speed: float = 0.0
    task: Optional["asyncio.Task[None]"] = None

    @property
    def total(self) -> int:
        return sum(file["size"] for file in self.files)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "repo_id": self.repo_id,
            "variant": self.variant,
            "status": self.status,
            "error": self.error,
            "received": self.received,
            "total": self.total,
            "speed": self.speed,
        }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 * CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


class DownloadManager:
    """Runs downloads one at a time, in the order they were asked for."""

    def __init__(self) -> None:
        self.downloads: Dict[str, Download] = {}
        self._turn = asyncio.Lock()

    def list(self) -> List[Dict[str, Any]]:
        return [download.to_dict() for download in self.downloads.values()]

    def start(
        self, repo_id: str, variant: str, files: List[Dict[str, Any]], root: Path
    ) -> Download:
        """Queue a download, or return the one already running for the same files."""
        for existing in list(self.downloads.values()):
            if (existing.repo_id, existing.variant) == (repo_id, variant):
                if existing.status in ACTIVE:
                    return existing
                del self.downloads[existing.id]
        for file in files:
            safe_target(root, repo_id, file["path"])
        download = Download(repo_id=repo_id, variant=variant, files=files, root=root)
        self.downloads[download.id] = download
        download.task = asyncio.create_task(self._run(download))
        return download

    async def cancel(self, download_id: str) -> bool:
        """Stop a download, or clear a finished one. Partial files stay, to resume later."""
        download = self.downloads.pop(download_id, None)
        if download is None:
            return False
        if download.task and not download.task.done():
            download.task.cancel()
            await asyncio.gather(download.task, return_exceptions=True)
        return True

    async def shutdown(self) -> None:
        for download_id in list(self.downloads):
            await self.cancel(download_id)

    async def _run(self, download: Download) -> None:
        try:
            async with self._turn:
                download.status = "downloading"
                self._check_space(download)
                finished = 0
                for file in download.files:
                    await self._fetch(download, file, finished)
                    finished += file["size"]
                    download.received = finished
                download.status = "done"
                logger.info("Downloaded {} {}", download.repo_id, download.variant)
        except asyncio.CancelledError:
            download.status = "cancelled"
            raise
        except DownloadError as error:
            download.status, download.error = "error", str(error)
        except OSError as error:
            logger.exception("Download failed")
            download.status, download.error = "error", f"Couldn't save the file: {error}"
        except Exception:
            logger.exception("Download failed")
            download.status = "error"
            download.error = "The download failed unexpectedly. Details are in the log."
        finally:
            download.speed = 0.0

    def _check_space(self, download: Download) -> None:
        download.root.mkdir(parents=True, exist_ok=True)
        remaining = 0
        for file in download.files:
            target = safe_target(download.root, download.repo_id, file["path"])
            if target.exists():
                continue
            part = target.with_name(target.name + ".part")
            remaining += file["size"] - (part.stat().st_size if part.exists() else 0)
        free = shutil.disk_usage(download.root).free
        if remaining > free - 1024**3:
            raise DownloadError(
                f"Not enough disk space: this needs {remaining / 1e9:.1f} GB "
                f"and {free / 1e9:.1f} GB is free."
            )

    async def _fetch(self, download: Download, file: Dict[str, Any], before: int) -> None:
        target = safe_target(download.root, download.repo_id, file["path"])
        if target.exists() and target.stat().st_size == file["size"]:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        url = f"{client.HUB_URL}/{download.repo_id}/resolve/main/{quote(file['path'])}"

        attempt = 0
        while not part.exists() or part.stat().st_size < file["size"]:
            size_before = part.stat().st_size if part.exists() else 0
            try:
                await self._stream(download, url, part, before)
                if part.stat().st_size < file["size"]:
                    # Such as the login page of a hotel's network, sent in place of the file.
                    raise httpx.ReadError("The answer was shorter than the file")
            except httpx.HTTPError as error:
                # Only count attempts that got nowhere, so a flaky line still finishes.
                progressed = part.exists() and part.stat().st_size > size_before
                attempt = 1 if progressed else attempt + 1
                if attempt >= MAX_ATTEMPTS:
                    raise DownloadError(
                        "The connection kept dropping. Try again to continue where it stopped."
                    ) from error
                await asyncio.sleep(min(2**attempt, 30))

        if part.stat().st_size != file["size"]:
            part.unlink()
            raise DownloadError("The file had the wrong size. Try downloading it again.")
        if file.get("sha256"):
            download.status, download.speed = "verifying", 0.0
            if await asyncio.to_thread(_sha256, part) != file["sha256"]:
                part.unlink()
                raise DownloadError("The file was damaged on the way. Try downloading it again.")
            download.status = "downloading"
        part.replace(target)

    async def _stream(self, download: Download, url: str, part: Path, before: int) -> None:
        offset = part.stat().st_size if part.exists() else 0
        headers = {**client.auth_headers(), "Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        async with (
            client.http_client() as http,
            http.stream("GET", url, headers=headers) as response,
        ):
            if response.status_code in (401, 403):
                raise DownloadError(
                    "This model needs a Hugging Face login. Accept its terms on huggingface.co, "
                    f"then add a line HF_TOKEN=... with your token to {settings_file()}, and "
                    "open the app again."
                )
            if response.status_code == 404:
                raise DownloadError("The file is no longer on Hugging Face.")
            response.raise_for_status()
            if offset and response.status_code != 206:
                offset = 0  # The server ignored the range, so start over.
            clock = asyncio.get_running_loop().time
            window_start, window_bytes = clock(), 0
            with part.open("ab" if offset else "wb") as handle:
                async for chunk in response.aiter_bytes(CHUNK):
                    await asyncio.to_thread(handle.write, chunk)
                    offset += len(chunk)
                    window_bytes += len(chunk)
                    download.received = before + offset
                    elapsed = clock() - window_start
                    if elapsed >= 1:
                        download.speed = window_bytes / elapsed
                        window_start, window_bytes = clock(), 0
