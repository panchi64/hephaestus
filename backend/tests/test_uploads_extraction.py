"""The upload extraction pipeline (UP-2): native PDF text, vision OCR, text files.

Also the home for the shared upload-test fakes and PDF fixtures (a hand-written
text-layer PDF, an image-only/scanned PDF via Pillow), imported by the service/route
tests so they aren't redefined."""

from __future__ import annotations

import io
from typing import final, override

from PIL import Image

from core.exceptions import DegradedCapabilityError
from services.upload_extraction import BasicExtractor, PreparedVisionOCR, VisionOCR

OWNER = "operator"


# --- shared fakes (the VisionOCR seam) ------------------------------------


@final
class _Prepared(PreparedVisionOCR):
    def __init__(self, text: str) -> None:
        self._text: str = text

    @override
    async def transcribe(self, image: bytes) -> str:
        return self._text


@final
class FakeVisionOCR(VisionOCR):
    """A vision model that always transcribes a page to the same canned text."""

    def __init__(self, text: str = "OCR-TEXT") -> None:
        self._text: str = text
        self.prepared: int = 0

    @override
    async def prepare(self, owner_id: str) -> _Prepared:
        self.prepared += 1
        return _Prepared(self._text)


@final
class NoVisionOCR(VisionOCR):
    """Stands in for an operator with no vision endpoint configured."""

    @override
    async def prepare(self, owner_id: str) -> _Prepared:
        raise DegradedCapabilityError("no vision-capable model endpoint configured")


@final
class FlakyVisionOCR(VisionOCR):
    """No vision until ``enabled`` is flipped — for the retry-after-config path."""

    def __init__(self) -> None:
        self.enabled: bool = False
        self._inner: FakeVisionOCR = FakeVisionOCR("OCR-TEXT")

    @override
    async def prepare(self, owner_id: str) -> _Prepared:
        if not self.enabled:
            raise DegradedCapabilityError("no vision-capable model endpoint configured")
        return await self._inner.prepare(owner_id)


# --- shared PDF / file fixtures -------------------------------------------


def text_pdf(text: str) -> bytes:
    return multipage_text_pdf(text)


def multipage_text_pdf(*pages: str) -> bytes:
    """A text-layer PDF with one Helvetica line per page. ``pages`` must be plain ASCII
    without parentheses or backslashes, which a PDF string literal would need escaped."""
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, text in enumerate(pages):
        stream = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>"
            ).encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def image_pdf() -> bytes:
    """An image-only (scanned-looking) PDF: one white page, no text layer."""
    buffer = io.BytesIO()
    Image.new("RGB", (300, 120), "white").save(buffer, format="PDF")
    return buffer.getvalue()


# --- tests -----------------------------------------------------------------


async def test_text_file_passes_through():
    extractor = BasicExtractor(NoVisionOCR())
    result = await extractor.extract(OWNER, b"plain notes here", "text/plain", "n.txt")
    assert result.text == "plain notes here"
    assert result.vision is False and result.note is None


async def test_native_pdf_text_is_extracted_without_vision():
    extractor = BasicExtractor(NoVisionOCR())
    result = await extractor.extract(
        OWNER, text_pdf("native marker zebra"), "application/pdf", "d.pdf"
    )
    assert "native marker zebra" in result.text
    assert result.vision is False and result.note is None


async def test_scanned_pdf_uses_vision_ocr():
    ocr = FakeVisionOCR("transcribed scan content")
    extractor = BasicExtractor(ocr)
    result = await extractor.extract(OWNER, image_pdf(), "application/pdf", "scan.pdf")
    assert result.text == "transcribed scan content"
    assert result.vision is True
    assert ocr.prepared == 1  # vision model resolved once for the document


async def test_scanned_pdf_without_vision_is_noted_not_failed():
    extractor = BasicExtractor(NoVisionOCR())
    result = await extractor.extract(OWNER, image_pdf(), "application/pdf", "scan.pdf")
    assert result.text == "" and result.vision is False
    assert result.note is not None and "vision model" in result.note


async def test_page_cap_is_reported_not_silent():
    extractor = BasicExtractor(NoVisionOCR(), max_pages=1)
    result = await extractor.extract(
        OWNER, multipage_text_pdf("page one alpha", "page two beta"), "application/pdf", "d.pdf"
    )
    assert "alpha" in result.text and "beta" not in result.text  # only page 1
    assert result.note is not None and "beyond" in result.note
