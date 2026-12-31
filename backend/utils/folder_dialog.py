"""Windows' own dialog for choosing a folder. Only the app's window can show it."""
from typing import Callable, Optional

# Set by launch.py while there is a window. Returns None when the person cancels.
ask: Optional[Callable[[], Optional[str]]] = None
