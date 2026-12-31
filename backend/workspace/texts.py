"""Reads text files, and writes them back the way they were stored."""
from dataclasses import dataclass
from pathlib import Path

from attachments import UnreadableFile, read_text

MAX_EDIT = 1024 * 1024  # Bytes. Larger files are rarely written by hand
MAX_READ = 20 * 1024 * 1024


@dataclass(frozen=True)
class Style:
    """How a text is stored. Models only ever see line ends as \\n."""

    encoding: str = "utf-8"
    windows_lines: bool = False


def decode(data: bytes) -> tuple[str, Style]:
    """The text of a file that can be stored again without losing anything."""
    if data.startswith(b"\xef\xbb\xbf"):
        encodings = ["utf-8-sig"]
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8", "cp1252"]
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\0" in text:
            break
        # Only when every line ends that way. Otherwise the ends stay as they are.
        windows = "\r\n" in text and "\n" not in text.replace("\r\n", "")
        style = Style(encoding, windows)
        shown = text.replace("\r\n", "\n") if windows else text
        if encode(shown, style) == data:
            return shown, style
    raise UnreadableFile("This isn't a text file that the app can change.")


def encode(text: str, style: Style) -> bytes:
    if style.windows_lines:
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    try:
        return text.encode(style.encoding)
    except UnicodeEncodeError:
        # Such as an emoji in a file from an older Windows program.
        return text.encode("utf-8")


def show(path: Path, data: bytes) -> str:
    """The text of any file that can be read, including PDF and Word files."""
    try:
        return decode(data)[0]
    except UnreadableFile:
        return read_text(path.name, data)
