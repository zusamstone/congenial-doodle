"""
What a model can do in a workspace: list, search and read files, and propose changes.
Changes never touch the folder. They wait here until the person keeps them.
"""
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from attachments import UnreadableFile
from workspace import texts
from workspace.place import NotAllowed, find, is_secret

MAX_LISTED = 300
MAX_FOUND = 40
MAX_LINE = 240  # Characters of a line that a search shows
SEARCH_SECONDS = 8
MAX_SEARCHED = 2 * 1024 * 1024  # Bytes of one file
# Made by programs, and large enough to hide the person's own files.
_SKIPPED = {"node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".idea",
            ".vs", "$recycle.bin", "system volume information"}


def _tool(
    name: str, about: str, needed: Dict[str, str], more: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    fields = {key: {"type": "string", "description": text} for key, text in needed.items()}
    return {"type": "function", "function": {
        "name": name, "description": about,
        "parameters": {
            "type": "object", "properties": {**fields, **(more or {})}, "required": list(needed),
        },
    }}


TOOLS = [
    _tool("list_files", "List the files in the workspace.", {}),
    _tool(
        "search", "Find the lines that contain a text, in all text files of the workspace.",
        {"text": "The text to find. Upper and lower case are the same."},
    ),
    _tool(
        "read_file", "Read a file.", {"path": "Path of the file, as list_files shows it"},
        {"from_line": {
            "type": "integer", "description": "Where to start in a long file. The first line is 1.",
        }},
    ),
    _tool(
        "edit_file", "Replace one piece of text in a file. Best for small changes.",
        {
            "path": "Path of the file",
            "old_text": "The exact text that is in the file now. It must occur exactly once.",
            "new_text": "The text to put there",
        },
    ),
    _tool(
        "write_file", "Create a new file, or replace everything in one.",
        {"path": "Path of the file", "content": "Everything that the file should contain"},
    ),
]
CHANGING = {"edit_file", "write_file"}


@dataclass
class Change:
    """A file as it was, and as the model wants it. `before` is None for a new file."""

    before: Optional[bytes]
    after: bytes


class ToolError(ValueError):
    """Told to the model, so that it can do better."""


@dataclass
class Workspace:
    root: Path
    room: int = 12_000  # Characters of a file that fit in one answer
    changes: Dict[str, Change] = field(default_factory=dict)
    _read: Set[str] = field(default_factory=set)

    def run(self, name: str, arguments: str) -> Tuple[str, Optional[str], bool]:
        """Use a tool. Returns what the model gets, the file it was about, and if it worked."""
        path: Optional[str] = None
        try:
            try:
                given = json.loads(arguments or "{}")
            except ValueError as error:
                raise ToolError("The call was cut off or isn't valid JSON. Write less at once.") \
                    from error
            if not isinstance(given, dict):
                raise ToolError("The arguments must be an object.")
            use: Optional[Callable[[Dict[str, Any]], str]] = {
                "list_files": self._list, "search": self._search, "read_file": self._show,
                "edit_file": self._edit, "write_file": self._write,
            }.get(name)
            if use is None:
                raise ToolError(f"There is no tool called {name}.")
            if name not in ("list_files", "search"):
                path = self._name(find(self.root, self._text(given, "path").strip()))
                given["path"] = path
            return use(given), path, True
        except (ToolError, NotAllowed, UnreadableFile) as error:
            return f"Error: {error}", path, False
        except OSError as error:
            return f"Error: The file can't be opened: {error.strerror}.", path, False

    @staticmethod
    def _text(given: Dict[str, Any], key: str) -> str:
        value = given.get(key)
        if not isinstance(value, str):
            raise ToolError(f"{key} is missing.")
        return value

    def _name(self, path: Path) -> str:
        """The path that the model sees. Windows takes any case, so use the one on the disk."""
        name = path.relative_to(self.root.resolve()).as_posix()
        known = {os.path.normcase(other): other for other in self.changes}
        return known.get(os.path.normcase(name), name)

    def _content(self, name: str) -> Optional[bytes]:
        """A file with the changes that wait, or None if there is no such file."""
        if name in self.changes:
            return self.changes[name].after
        path = self.root / name
        if path.is_dir():
            raise ToolError("This is a folder. Use the path of a file.")
        if not path.is_file():
            return None
        if path.stat().st_size > texts.MAX_READ:
            raise ToolError("This file is too large.")
        return path.read_bytes()

    def _files(self) -> Iterator[str]:
        """Paths of the files that the model may know about, without following links."""
        root = self.root.resolve()
        found = set()
        for folder, folders, files in os.walk(root):
            inner = Path(folder).relative_to(root)
            folders[:] = sorted(
                name for name in folders
                if name.lower() not in _SKIPPED and not is_secret(inner / name)
                # A link, or what Windows calls a junction, can lead out of the workspace.
                and os.path.realpath(os.path.join(folder, name)) == os.path.join(folder, name)
            )
            for name in sorted(files):
                path = Path(folder) / name
                if not is_secret(inner / name) and not path.is_symlink():
                    found.add((inner / name).as_posix())
                    yield (inner / name).as_posix()
        yield from (name for name in sorted(self.changes) if name not in found)

    def _list(self, _given: Dict[str, Any]) -> str:
        names = []
        for name in self._files():
            if len(names) == MAX_LISTED:
                names.append(f"There are more than {MAX_LISTED} files. Use search to find others.")
                break
            names.append(name)
        return "\n".join(names) or "The workspace is empty."

    def _search(self, given: Dict[str, Any]) -> str:
        wanted = self._text(given, "text").strip().lower()
        if not wanted:
            raise ToolError("text is empty.")
        lines: List[str] = []
        deadline = time.monotonic() + SEARCH_SECONDS
        for name in self._files():
            if time.monotonic() > deadline:
                lines.append("The search took too long, so some files are missing.")
                break
            try:
                path = self.root / name
                if name not in self.changes and path.stat().st_size > MAX_SEARCHED:
                    continue
                text, _ = texts.decode(self._content(name) or b"")
            except (OSError, UnreadableFile, ToolError):
                continue
            for number, line in enumerate(text.split("\n"), 1):
                if wanted in line.lower():
                    if len(lines) == MAX_FOUND:
                        lines.append("There are more. Search for something more exact.")
                        return "\n".join(lines)
                    at = max(0, line.lower().find(wanted) - MAX_LINE // 2)
                    lines.append(f"{name}, line {number}: {line[at : at + MAX_LINE].strip()}")
        return "\n".join(lines) or "Nothing was found. PDF and Word files aren't searched."

    def _show(self, given: Dict[str, Any]) -> str:
        name = given["path"]
        data = self._content(name)
        if data is None:
            raise ToolError("There is no such file. Use list_files to see what there is.")
        text = texts.show(self.root / name, data) if data else ""
        self._read.add(name)
        if not text:
            return "The file is empty."
        try:
            start = max(1, int(given.get("from_line") or 1))
        except (TypeError, ValueError) as error:
            raise ToolError("from_line must be a number.") from error
        lines = text.split("\n")
        if start > len(lines):
            raise ToolError(f"The file has only {len(lines)} lines.")
        shown, size = [], 0
        for line in lines[start - 1 :]:
            size += len(line) + 1
            if size > self.room:
                if not shown:
                    shown.append(line[: self.room] + " [This line is longer.]")
                break
            shown.append(line)
        end = start + len(shown) - 1
        if start == 1 and end == len(lines):
            return text
        rest = f" Use from_line {end + 1} to go on." if end < len(lines) else ""
        return "\n".join(shown) + f"\n[Lines {start} to {end} of {len(lines)}.{rest}]"

    def _propose(self, name: str, data: bytes) -> None:
        if len(data) > texts.MAX_EDIT:
            raise ToolError("This would be too large for one file.")
        known = self.changes.get(name)
        before = known.before if known else self._content(name)
        if before == data:
            self.changes.pop(name, None)
        else:
            self.changes[name] = Change(before, data)
        self._read.add(name)

    def _edit(self, given: Dict[str, Any]) -> str:
        name = given["path"]
        old = self._text(given, "old_text").replace("\r\n", "\n")
        new = self._text(given, "new_text").replace("\r\n", "\n")
        data = self._content(name)
        if data is None:
            raise ToolError("There is no such file. Use write_file to create it.")
        if len(data) > texts.MAX_EDIT:
            raise ToolError("This file is too large to change.")
        text, style = texts.decode(data)
        count = text.count(old) if old else 0
        if count != 1:
            raise ToolError(
                f"old_text occurs {count} times, and it must occur exactly once. "
                + ("Add the lines around it." if count else "Read the file and copy it exactly.")
            )
        if old == new:
            raise ToolError("old_text and new_text are the same.")
        self._propose(name, texts.encode(text.replace(old, new), style))
        return "The change is ready. The person decides whether to keep it."

    def _write(self, given: Dict[str, Any]) -> str:
        name, content = given["path"], self._text(given, "content")
        data = self._content(name)
        style = texts.Style()
        if data is not None:
            if name not in self._read:
                raise ToolError("This file exists already. Read it before you replace it.")
            if len(data) > texts.MAX_EDIT:
                raise ToolError("This file is too large to change.")
            text, style = texts.decode(data)
            if text.endswith("\n") and content and not content.endswith("\n"):
                content += "\n"
        elif Path(name).suffix.lower() in (".pdf", ".docx", ".xlsx", ".pptx"):
            raise ToolError("Only text files can be written. Use .md or .txt.")
        self._propose(name, texts.encode(content.replace("\r\n", "\n"), style))
        return "The file is ready. The person decides whether to keep it."
