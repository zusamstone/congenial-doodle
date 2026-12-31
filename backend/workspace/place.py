"""Decides which folders a model may work in, and which files there it never gets."""
import os
import re
import sys
from pathlib import Path, PureWindowsPath
from typing import List, Optional

from utils.portable_paths import get_data_dir
from utils.safe_paths import inside

# Windows takes these names for devices, in any folder and with any ending.
_DEVICE = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?", re.I)

_SECRET_FOLDERS = {".git", ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker"}
_SECRET = re.compile(
    r"\.env(\..*)?|.*\.env|.*\.(pem|key|pfx|p12|kdbx?|ppk|jks|keystore|ovpn)"
    r"|id_(rsa|dsa|ecdsa|ed25519).*|\.(npmrc|netrc|pypirc|pgpass|htpasswd|git-credentials)|_netrc"
    r"|(credentials|secrets?|passwords?)(\.[^.]*)?",
    re.I,
)


class NotAllowed(ValueError):
    """A folder or file that is off limits, with the reason worded for the person."""


def is_secret(relative: Path) -> bool:
    """Whether a file usually holds passwords or keys, going by its name."""
    # Windows ignores dots and spaces at the end of a name.
    parts = [part.rstrip(". ").lower() for part in relative.parts]
    return any(part in _SECRET_FOLDERS or _SECRET.fullmatch(part) for part in parts)


def find(root: Path, relative: str) -> Path:
    """The file that a model asked for, or NotAllowed."""
    path = inside(root, relative)
    if path is None or path == root.resolve():
        raise NotAllowed("This isn't a file inside the workspace. Use a path from list_files.")
    inner = path.relative_to(root.resolve())
    asked = PureWindowsPath(relative)
    if any(_DEVICE.fullmatch(part.rstrip(". ")) for part in (*inner.parts, *asked.parts)):
        raise NotAllowed("Windows doesn't allow this file name.")
    # Both names count, since a link can have a harmless one.
    if is_secret(inner) or is_secret(Path(*asked.parts)):
        raise NotAllowed("This file may hold passwords or keys, so the app keeps it closed.")
    return path


def _is_network(path: PureWindowsPath) -> bool:
    if path.drive.startswith("\\\\"):
        return True
    if sys.platform != "win32":
        return False
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(f"{path.drive}\\") == 4  # DRIVE_REMOTE


def _off_limits() -> List[Path]:
    """Folders that belong to the system or to programs."""
    names = (
        "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData",
        "APPDATA", "LOCALAPPDATA",
    )
    found = [Path(os.environ[name]) for name in names if os.environ.get(name)]
    if sys.platform != "win32":
        found += [Path(name) for name in ("/etc", "/usr", "/bin", "/sbin", "/lib", "/boot", "/dev",
                                          "/proc", "/sys", "/System", "/Library")]
    return [*found, get_data_dir()]


def choose(text: str) -> Path:
    """The folder that the person chose, or NotAllowed."""
    text = text.strip().strip('"').strip()
    # Before anything looks at the path: on Windows, a look at \\server\share signs in there.
    if _is_network(PureWindowsPath(text)):
        raise NotAllowed("Choose a folder on this PC. Folders on a network can't be used.")
    path = Path(text).expanduser()
    if not text or "\0" in text or not path.is_absolute():
        raise NotAllowed("Enter the full path of the folder.")
    try:
        path = path.resolve()
        if not path.is_dir():
            raise NotAllowed("There is no such folder.")
        if _is_network(PureWindowsPath(str(path))):
            raise NotAllowed("Choose a folder on this PC. Folders on a network can't be used.")
        home = Path.home().resolve()
        if path == Path(path.anchor) or home.is_relative_to(path):
            raise NotAllowed("That is too much at once. Choose a folder with one kind of work.")
        for other in _off_limits():
            other = other.resolve()
            if path.is_relative_to(other) or other.is_relative_to(path):
                raise NotAllowed("This folder belongs to Windows or to a program. Choose another.")
        if is_secret(Path(*path.parts[1:])):
            raise NotAllowed("This folder may hold passwords or keys. Choose another.")
    except OSError as error:
        raise NotAllowed(f"This folder can't be opened: {error.strerror}.") from error
    return path


def still_there(folder: Optional[str]) -> Optional[Path]:
    """The folder of a chat, if it can be used now."""
    try:
        return choose(folder) if folder else None
    except NotAllowed:
        return None
