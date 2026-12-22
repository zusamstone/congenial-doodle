import io
import zipfile

import pytest

from attachments import UnreadableFile, read_text, with_files


def make_pdf(text: str) -> bytes:
    """The smallest PDF with one line of text."""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return pdf + (
        b"xref\n0 6\n0000000000 65535 f \n%strailer << /Size 6 /Root 1 0 R >>\n"
        b"startxref\n%d\n%%%%EOF" % (table, len(pdf))
    )


def make_word(body: str) -> bytes:
    names = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr(
            "word/document.xml", f"<w:document {names}><w:body>{body}</w:body></w:document>"
        )
    return file.getvalue()


def test_reads_pdf_and_word() -> None:
    assert read_text("a.pdf", make_pdf("Zucchini grow fast")) == "Zucchini grow fast"
    body = (
        "<w:p><w:r><w:t>One</w:t><w:tab/><w:t>two</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Three</w:t></w:r></w:p>"
    )
    assert read_text("a.docx", make_word(body)) == "One\ttwo\nThree"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_reads_text_in_common_encodings(encoding: str) -> None:
    assert read_text("notes.txt", "Café costs 3".encode(encoding)) == "Café costs 3"


@pytest.mark.parametrize(
    ("name", "data", "reason"),
    [
        ("photo.png", b"\x89PNG\r\n\x00\x00", "not this kind"),
        ("a.pdf", b"%PDF-1.4 nonsense", "damaged"),
        ("a.pdf", make_pdf(""), "no text"),
        ("a.docx", b"nonsense", "damaged"),
        ("empty.txt", b"  \n", "no text"),
    ],
)
def test_says_why_a_file_cannot_be_used(name: str, data: bytes, reason: str) -> None:
    with pytest.raises(UnreadableFile, match=reason):
        read_text(name, data)


def test_puts_files_before_the_question() -> None:
    sent = with_files("Why?", [{"name": "a.txt", "text": "Because"}])
    assert sent == '<file name="a.txt">\nBecause\n</file>\n\nWhy?'
    assert with_files("Why?", []) == "Why?"
