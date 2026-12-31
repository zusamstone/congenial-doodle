"""
The models that LM Studio has downloaded on this PC.

They can be used where they are, so nobody downloads the same gigabytes twice. The app
only reads that folder. Deleting a model there stays up to LM Studio.
"""
import json
from pathlib import Path
from typing import Optional

# In front of the ids of these models. A colon can't be in the name of a file on Windows.
PREFIX = "lm-studio:/"


def _home(user: Path) -> Path:
    """LM Studio's own folder, which can be moved: a file then says where it is."""
    try:
        moved = (user / ".lmstudio-home-pointer").read_text(encoding="utf-8").strip()
        if moved and Path(moved).is_absolute():
            return Path(moved)
    except (OSError, ValueError):
        pass
    old = user / ".cache" / "lm-studio"
    return old if old.is_dir() and not (user / ".lmstudio").is_dir() else user / ".lmstudio"


def models_folder(user: Optional[Path] = None) -> Optional[Path]:
    """Where LM Studio keeps its models, or None if it isn't on this PC."""
    user = user or Path.home()
    home = _home(user)
    folder = home / "models"
    try:
        # The same file also holds logins, so nothing else of it is kept or logged.
        chosen = json.loads((home / "settings.json").read_text(encoding="utf-8-sig")).get(
            "downloadsFolder"
        )
        if isinstance(chosen, str) and chosen.strip():
            path = Path(chosen.strip())
            folder = user / path.relative_to("~") if path.parts[0] == "~" else path
    except (OSError, ValueError, AttributeError):
        pass
    try:
        return folder if folder.is_absolute() and folder.is_dir() else None
    except OSError:
        return None  # Such as a drive that isn't connected
