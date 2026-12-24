"""Paths that come from outside: a request, or the file list of a repository."""
from pathlib import Path, PureWindowsPath
from typing import Optional


def inside(root: Path, relative: str) -> Optional[Path]:
    """
    The path of a file below `root`, or None if it would be anywhere else.

    The text is checked before the disk is touched. On Windows, only looking at a path
    such as //server/share signs in to that server, which hands it the person's login.
    """
    parts = PureWindowsPath(relative)
    if not parts.parts or parts.drive or parts.root or ".." in parts.parts:
        return None
    if ":" in relative or "\0" in relative:
        return None  # A colon can open a hidden stream of another file
    path = (root / relative).resolve()
    return path if path.is_relative_to(root.resolve()) else None
