"""Stores proposed changes until the person keeps or discards them, and undoes kept ones."""
import base64
import difflib
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from attachments import UnreadableFile
from database.models import FileChange, utcnow
from workspace import texts
from workspace.place import NotAllowed, find
from workspace.tools import Change

MAX_SHOWN = 600  # Lines of a comparison
AROUND = 3  # Unchanged lines around each change
MOST_LINES = 20_000  # Comparing more than this takes too long


busy: Set[int] = set()  # Chats where a model is changing the files that wait


class Changed(Exception):
    """The file on the disk isn't what it was, so nothing was written."""


async def waiting(db: AsyncSession, chat_id: int) -> List[FileChange]:
    found = await db.scalars(
        select(FileChange)
        .where(FileChange.chat_id == chat_id, FileChange.kept_at.is_(None))
        .order_by(FileChange.path)
    )
    return list(found)


async def kept(db: AsyncSession, chat_id: int) -> List[FileChange]:
    """Newest first."""
    found = await db.scalars(
        select(FileChange)
        .where(FileChange.chat_id == chat_id, FileChange.kept_at.is_not(None))
        .order_by(FileChange.kept_at.desc(), FileChange.id.desc())
    )
    return list(found)


def _moment(question: int, after: bytes) -> List[Any]:
    return [question, base64.b64encode(after).decode()]


async def store(
    db: AsyncSession, chat_id: int, root: Path, question: int, changes: Dict[str, Change]
) -> None:
    """Make what waits in the database the same as in the workspace that a model used."""
    rows = {row.path: row for row in await waiting(db, chat_id)}
    for path, row in rows.items():
        if path not in changes:
            await db.delete(row)
    for path, change in changes.items():
        row = rows.get(path)
        if row is None:
            db.add(FileChange(
                chat_id=chat_id, root=str(root), path=path, before=change.before,
                after=change.after, history=[_moment(question, change.after)],
            ))
        elif row.after != change.after:
            before = [moment for moment in row.history if moment[0] != question]
            row.history = [*before, _moment(question, change.after)]
            row.after = change.after
    await db.commit()


async def take_back(db: AsyncSession, chat_id: int, question: int) -> None:
    """Undo what was proposed in reply to this message or a later one, without committing."""
    for row in await waiting(db, chat_id):
        left = [moment for moment in row.history if moment[0] < question]
        if not left:
            await db.delete(row)
        elif len(left) < len(row.history):
            row.history, row.after = left, base64.b64decode(left[-1][1])


def _now(row: FileChange) -> tuple[Path, Optional[bytes]]:
    path = find(Path(row.root), row.path)
    if path.is_dir():
        raise NotAllowed("There is a folder with this name now.")
    return path, path.read_bytes() if path.is_file() else None


def _write(path: Path, data: bytes) -> None:
    """Replace a file in one go, so that a full disk or a crash can't leave half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".doodle-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if path.exists():
            os.chmod(name, path.stat().st_mode)
        elif os.name != "nt":
            os.chmod(name, 0o644)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def keep(row: FileChange) -> None:
    """
    Write a change to the disk. If the file isn't what the model read, nothing is written,
    and the change is compared to what is there now.
    """
    path, now = _now(row)
    if now != row.before and now != row.after:
        row.before = now
        raise Changed
    if now != row.after:
        _write(path, row.after)
    row.kept_at = utcnow()


def undo(row: FileChange) -> None:
    """Put back what was there. The change waits again after that."""
    path, now = _now(row)
    if now != row.before:
        if now != row.after:
            raise Changed
        if row.before is None:
            path.unlink()
        else:
            _write(path, row.before)
    row.kept_at = None


def compare(before: Optional[bytes], after: bytes) -> Dict[str, Any]:
    """The lines that differ, with some around them."""
    try:
        old = texts.decode(before)[0].splitlines() if before else []
        new = texts.decode(after)[0].splitlines() if after else []
    except UnreadableFile:
        old = new = []
    if len(old) + len(new) > MOST_LINES:
        return {"lines": [], "added": len(new), "removed": len(old), "cut": True}
    lines: List[Dict[str, Any]] = []
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=len(old) + len(new) > 4000)
    for group in matcher.get_grouped_opcodes(AROUND):
        if lines or group[0][1] > 0:
            lines.append({"kind": "gap", "text": ""})
        for kind, old_from, old_to, new_from, new_to in group:
            if kind == "equal":
                lines += [{"kind": "same", "text": line} for line in old[old_from:old_to]]
                continue
            removed += old_to - old_from
            added += new_to - new_from
            lines += [{"kind": "removed", "text": line} for line in old[old_from:old_to]]
            lines += [{"kind": "added", "text": line} for line in new[new_from:new_to]]
    return {
        "lines": lines[:MAX_SHOWN], "added": added, "removed": removed,
        "cut": len(lines) > MAX_SHOWN,
        # What a model that got something wrong often does.
        "loses_most": len(old) > 0 and removed > len(old) / 2 and len(new) < len(old) * 0.7,
    }


def describe(row: FileChange) -> Dict[str, Any]:
    return {
        "id": row.id, "path": row.path, "new": row.before is None,
        "kept": row.kept_at is not None, **compare(row.before, row.after),
    }
