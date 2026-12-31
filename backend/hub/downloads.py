"""Downloads models from Hugging Face, with progress, resume and checksum checks."""
import asyncio
import hashlib
import json
import shutil
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from loguru import logger

import library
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
    """One model version being downloaded. A file can be from a repository of its own."""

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

    def target(self, file: Dict[str, Any]) -> Path:
        """Where a file goes."""
        return safe_target(self.root, file.get("repo_id") or self.repo_id, file["path"])

    def on_disk(self) -> int:
        """How much of it is there already."""
        size = 0
        for file in self.files:
            target = self.target(file)
            for path in (target, _part_of(target)):
                if path.is_file():
                    size += min(path.stat().st_size, file["size"])
                    break
        return size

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


def _part_of(target: Path) -> Path:
    return target.with_name(target.name + ".part")


def _sha256(path: Path, stop: threading.Event) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while not stop.is_set() and (chunk := handle.read(8 * CHUNK)):
            digest.update(chunk)
    return digest.hexdigest()


class DownloadManager:
    """
    Runs downloads one at a time, in the order they were asked for. The unfinished ones are
    noted in a file, so that the person can continue them after opening the app again.
    """

    def __init__(self, notes: Optional[Path] = None) -> None:
        self.downloads: Dict[str, Download] = {}
        self._turn = asyncio.Lock()
        self._notes = notes
        self._read_notes()

    def _read_notes(self) -> None:
        if self._notes is None or not self._notes.is_file():
            return
        try:
            for note in json.loads(self._notes.read_text(encoding="utf-8")):
                download = Download(
                    repo_id=note["repo_id"], variant=note["variant"], files=note["files"],
                    root=Path(note["root"]), status="paused",
                )
                download.received = download.on_disk()
                self.downloads[download.id] = download
        except (OSError, ValueError, KeyError, TypeError, DownloadError) as error:
            logger.warning("Couldn't read the unfinished downloads: {}", error)

    def _write_notes(self) -> None:
        if self._notes is None:
            return
        notes = [
            {"repo_id": download.repo_id, "variant": download.variant, "files": download.files,
             "root": str(download.root)}
            for download in self.downloads.values() if download.status != "done"
        ]
        try:
            self._notes.write_text(json.dumps(notes), encoding="utf-8")
        except OSError as error:
            logger.warning("Couldn't note the unfinished downloads: {}", error)

    def list(self) -> List[Dict[str, Any]]:
        return [download.to_dict() for download in self.downloads.values()]

    def unfinished(self, repo_id: str) -> List[str]:
        """The versions of a repository that are still being downloaded, or may be continued."""
        return [
            download.variant for download in self.downloads.values()
            if download.repo_id == repo_id and download.status != "done"
        ]

    def start(
        self, repo_id: str, variant: str, files: List[Dict[str, Any]], root: Path
    ) -> Download:
        """Queue a download, or return the one already running for the same files."""
        for existing in list(self.downloads.values()):
            if (existing.repo_id, existing.variant) == (repo_id, variant):
                if existing.status in ACTIVE:
                    return existing
                self._forget_changed(existing, files)
                del self.downloads[existing.id]
        download = Download(repo_id=repo_id, variant=variant, files=files, root=root)
        for file in files:
            download.target(file)
        self.downloads[download.id] = download
        download.task = asyncio.create_task(self._run(download))
        self._write_notes()
        return download

    @staticmethod
    def _forget_changed(earlier: Download, files: List[Dict[str, Any]]) -> None:
        """
        Delete what is there of files that Hugging Face has replaced since. Going on with
        them would join two different files, which shows only after the whole download.
        """
        now = {file["path"]: file for file in files}
        for file in earlier.files:
            new = now.get(file["path"])
            same = new and (new["size"], new.get("sha256")) == (file["size"], file.get("sha256"))
            if not same:
                _part_of(earlier.target(file)).unlink(missing_ok=True)

    async def pause(self, download_id: str) -> bool:
        """Stop a download. What is there already stays, to continue later."""
        download = self.downloads.get(download_id)
        if download is None:
            return False
        if download.task and not download.task.done():
            download.task.cancel()
            await asyncio.gather(download.task, return_exceptions=True)
            if download.status in ACTIVE:
                download.status = "paused"  # It hadn't begun to run
        return True

    async def remove(self, download_id: str) -> bool:
        """Clear a finished download, or give up on one and delete what is there of it."""
        if not await self.pause(download_id):
            return False
        download = self.downloads.pop(download_id, None)
        if download and download.status != "done":
            await asyncio.to_thread(self._delete_files, download)
        self._write_notes()
        return True

    @staticmethod
    def _delete_files(download: Download) -> None:
        for file in download.files:
            target = download.target(file)
            _part_of(target).unlink(missing_ok=True)
        for file in download.files:
            target = download.target(file)
            library.delete_incomplete(download.root, target)

    async def shutdown(self) -> None:
        for download_id in list(self.downloads):
            await self.pause(download_id)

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
            download.status = "paused"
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
            self._write_notes()

    def _check_space(self, download: Download) -> None:
        download.root.mkdir(parents=True, exist_ok=True)
        remaining = 0
        for file in download.files:
            target = download.target(file)
            if target.exists():
                continue
            part = _part_of(target)
            remaining += file["size"] - (part.stat().st_size if part.exists() else 0)
        free = shutil.disk_usage(download.root).free
        if remaining > free - 1024**3:
            raise DownloadError(
                f"Not enough disk space: this needs {remaining / 1e9:.1f} GB "
                f"and {free / 1e9:.1f} GB is free."
            )

    async def _fetch(self, download: Download, file: Dict[str, Any], before: int) -> None:
        target = download.target(file)
        if target.exists() and target.stat().st_size == file["size"]:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        part = _part_of(target)
        # The exact version that the size and checksum are of, when that is known.
        revision = quote(str(file.get("revision") or "main"), safe="")
        repo_id = file.get("repo_id") or download.repo_id
        url = f"{client.HUB_URL}/{repo_id}/resolve/{revision}/{quote(file['path'])}"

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
            stop = threading.Event()
            try:
                found = await asyncio.to_thread(_sha256, part, stop)
            finally:
                stop.set()  # Windows can't delete the file while it's being read
            if found != file["sha256"]:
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
            if client.needs_login(response):
                raise DownloadError(
                    "This model needs a Hugging Face login. Accept its terms on huggingface.co, "
                    "then paste your access token in Settings (or add HF_TOKEN=... to "
                    f"{settings_file()})."
                )
            if response.status_code in (401, 404):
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
