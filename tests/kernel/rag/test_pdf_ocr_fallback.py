"""Scanned PDF pages fall back to OCR in the standard ingestion loader."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from pypdf import PdfWriter

from rkjo_kernel.rag.loaders import CompositeDocumentLoader


@dataclass
class _Result:
    text: str


class _FakeOCR:
    def __init__(self, text: str = "Texte reconnu par OCR sur une page scannée.", fail: bool = False):
        self.text = text
        self.fail = fail
        self.calls: list[int] = []

    def recognize_page(self, *, pdf_path, tenant_id, document_id, page_number):
        self.calls.append(page_number)
        if self.fail:
            raise RuntimeError("Local OCR dependencies missing: pdftoppm/tesseract.")
        return _Result(self.text)


def _blank_pdf(tmp_path: Path, pages: int = 2) -> Path:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    path = tmp_path / "scan.pdf"
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def test_scanned_pages_are_ocred(tmp_path):
    ocr = _FakeOCR()
    loaded = CompositeDocumentLoader(ocr=ocr).load(_blank_pdf(tmp_path))
    assert ocr.calls == [1, 2]
    assert "Texte reconnu par OCR" in loaded.content
    assert loaded.metadata["ocr_pages"] == [1, 2]


def test_without_ocr_scanned_pdf_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="OCR is disabled"):
        CompositeDocumentLoader().load(_blank_pdf(tmp_path))


def test_ocr_failure_is_reported_as_no_text(tmp_path):
    with pytest.raises(ValueError, match="no extractable text"):
        CompositeDocumentLoader(ocr=_FakeOCR(fail=True)).load(_blank_pdf(tmp_path))
