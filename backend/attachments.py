"""Reads the text of files that the person attaches to a message."""
import base64
import io
import re
import zipfile
from pathlib import PurePath
from typing import Tuple
from xml.etree import ElementTree

from loguru import logger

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
        else f"[Picture: {file['name']}]" if "picture" in file
        else f"[File: {file['name']}]"
        for file in files
    ]
    return "\n\n".join([*parts, content])
