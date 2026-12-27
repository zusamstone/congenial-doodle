"""Reads the text of files that the person attaches to a message."""
import base64
import hashlib
import io
import re
import zipfile
from pathlib import PurePath
from typing import Any, Optional, Tuple
from xml.etree import ElementTree

from loguru import logger

from utils.portable_paths import get_attachments_dir
from utils.safe_paths import inside

MAX_FILE = 50 * 1024 * 1024
MAX_TEXT = 4_000_000  # Characters, far more than any model here can look back on
# Word documents are compressed, so a small one could unpack into something huge.
MAX_XML = 200 * 1024 * 1024
CHARACTERS_PER_TOKEN = 4  # About right for English, and only used for advice

PICTURE_TOKENS = 1000  # Roughly what a picture takes. Models differ a lot.
_PICTURE = re.compile(r"data:image/(jpeg|png);base64,")
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class UnreadableFile(ValueError):
    """A file that can't be used, with the reason worded for the person."""


def read_text(name: str, data: bytes) -> str:
    """The text of a file, or UnreadableFile."""
    kind = PurePath(name).suffix.lower()
    if data.startswith(b"%PDF-") or kind == ".pdf":
        text = _pdf(data)
    elif kind == ".docx":
        text = _word(data)
    else:
        text = _plain(data)
    # Null characters can hide in documents, and the engine can't take them.
    text = text.replace("\x00", "").strip()
    if not text:
        raise UnreadableFile(
            "There is no text in this file. If it's a scan or a picture, the app can't read it yet."
        )
    if len(text) > MAX_TEXT:
        raise UnreadableFile("This file has too much text for a model to read.")
    return text


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import FileNotDecryptedError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnreadableFile("This PDF is protected with a password.")
        return "\n\n".join(page.extract_text() for page in reader.pages)
    except UnreadableFile:
        raise
    except FileNotDecryptedError as error:
        raise UnreadableFile("This PDF is protected with a password.") from error
    except Exception as error:  # Broken PDFs fail in many different ways
        logger.warning("Couldn't read a PDF: {}", error)
        raise UnreadableFile("This PDF couldn't be read. It may be damaged.") from error


def _word(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.getinfo("word/document.xml").file_size > MAX_XML:
                raise UnreadableFile("This file has too much text for a model to read.")
            root = ElementTree.fromstring(archive.read("word/document.xml"))
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError, RuntimeError) as error:
        raise UnreadableFile("This Word file couldn't be read. It may be damaged.") from error
    lines = []
    for paragraph in root.iter(f"{_WORD}p"):
        pieces = []
        for node in paragraph.iter():
            if node.tag == f"{_WORD}t":
                pieces.append(node.text or "")
            elif node.tag == f"{_WORD}tab":
                pieces.append("\t")
            elif node.tag == f"{_WORD}br":
                pieces.append("\n")
        lines.append("".join(pieces))
    return "\n".join(lines)


def _plain(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:8192]:
        raise UnreadableFile(
            "The app can read text, code, PDF and Word (.docx) files, not this kind."
        )
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")  # Older Windows programs


def read_picture(data_url: str) -> Tuple[str, bytes]:
    """The type and content of a picture that the interface sent, or UnreadableFile."""
    match = _PICTURE.match(data_url)
    kinds = {"jpeg": b"\xff\xd8\xff", "png": b"\x89PNG"}
    try:
        data = base64.b64decode(data_url[match.end() :], validate=True) if match else b""
    except ValueError:
        data = b""
    if not match or not data.startswith(kinds[match.group(1)]):
        raise UnreadableFile("This picture couldn't be read.")
    return f"image/{match.group(1)}", data


def about_tokens(text: str) -> int:
    """Other alphabets take more tokens than English does."""
    other = 0 if text.isascii() else sum(1 for character in text if character > "\u024f")
    return (len(text) - other) // CHARACTERS_PER_TOKEN + other * 2 // 3


def with_files(content: str, files: list[dict[str, str]]) -> str:
    """
    The message as the model gets it: every file with its name, then the question. Of a
    picture this has the name, and the picture itself goes along separately. A file without
    a text is too long, so parts of it come with the newest question.
    """
    parts = [
        f'<file name="{file["name"]}">\n{file["text"]}\n</file>' if "text" in file
        else f"[Picture: {file['name']}]" if file.get("picture")
        else f"[File: {file['name']}]"
        for file in files
    ]
    return "\n\n".join([*parts, content])


def store_files(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Save file texts and pictures under data/attachments by SHA-256 and return metadata."""
    if not files:
        return []
    folder = get_attachments_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stored: list[dict[str, Any]] = []
    for file in files:
        if "blob" in file:
            stored.append(file)
            continue
        if "text" in file:
            raw = file["text"].encode("utf-8")
            name = f"{hashlib.sha256(raw).hexdigest()}.txt"
            target = folder / name
            if not target.exists():
                target.write_bytes(raw)
            stored.append({
                "name": file["name"], "blob": name, "tokens": about_tokens(file["text"]),
            })
        elif "picture" in file:
            kind, raw = read_picture(file["picture"])
            ext = "jpg" if kind == "image/jpeg" else "png"
            name = f"{hashlib.sha256(raw).hexdigest()}.{ext}"
            target = folder / name
            if not target.exists():
                target.write_bytes(raw)
            stored.append({
                "name": file["name"], "picture": True, "media_type": kind, "blob": name,
            })
    return stored


def load_file_text(file: dict[str, Any]) -> Optional[str]:
    """Read an attached file's text, supporting both inline rows and externalized blobs."""
    if isinstance(file.get("text"), str):
        return file["text"]
    blob = file.get("blob")
    if not isinstance(blob, str) or file.get("picture"):
        return None
    target = inside(get_attachments_dir(), blob)
    if target is None or not target.is_file():
        return None
    try:
        return target.read_text(encoding="utf-8")
    except OSError:
        return None


def load_picture_bytes(file: dict[str, Any]) -> Optional[Tuple[str, bytes]]:
    """Read an attached picture's media type and bytes from inline data or blob storage."""
    picture = file.get("picture")
    if isinstance(picture, str):
        return read_picture(picture)
    blob = file.get("blob")
    if picture is True and isinstance(blob, str):
        target = inside(get_attachments_dir(), blob)
        if target is None or not target.is_file():
            return None
        try:
            kind = str(file.get("media_type") or "image/jpeg")
            return kind, target.read_bytes()
        except OSError:
            return None
    return None


def load_picture_url(file: dict[str, Any]) -> Optional[str]:
    """Return an attached picture as a data URL for llama-server."""
    picture = file.get("picture")
    if isinstance(picture, str):
        return picture
    loaded = load_picture_bytes(file)
    if loaded is None:
        return None
    kind, data = loaded
    return f"data:{kind};base64,{base64.b64encode(data).decode()}"


def prune_blobs(keep: set[str]) -> None:
    """Delete attachment blobs that are no longer referenced by any message."""
    folder = get_attachments_dir()
    if not folder.is_dir():
        return
    for entry in folder.iterdir():
        if entry.is_file() and entry.name not in keep:
            entry.unlink(missing_ok=True)
