import shutil
import subprocess
from pathlib import Path

import pytest

from rkjo_kernel.rag import loaders
from rkjo_kernel.rag.ingestion import _embed_all


def _make_pdf(path: Path, pages: list[str]) -> None:
    pytest.importorskip("reportlab")
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path))
    for text in pages:
        if text:
            c.drawString(72, 720, text)
        c.showPage()
    c.save()


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler not installed")
def test_pdftotext_splits_pages_and_keeps_empty_ones(tmp_path):
    pdf = tmp_path / "doc.pdf"
    _make_pdf(pdf, ["Article 544 La propriete est le droit de jouir", "", "Article 545 Nul ne peut etre contraint"])
    pages = loaders._extract_pages(pdf)
    assert len(pages) == 3
    assert "Article 544" in pages[0] and not pages[1].strip() and "Article 545" in pages[2]


def test_falls_back_to_pypdf_when_pdftotext_fails(tmp_path, monkeypatch):
    pdf = tmp_path / "doc.pdf"
    _make_pdf(pdf, ["Bonjour le monde entier ici"])

    def boom(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "pdftotext")

    monkeypatch.setattr(loaders.subprocess, "run", boom)
    assert "Bonjour" in loaders._extract_pages(pdf)[0]


def test_scanned_pages_are_ocred_and_in_order(tmp_path):
    pdf = tmp_path / "scan.pdf"
    _make_pdf(pdf, ["", "Texte deja present sur cette page", ""])

    class FakeOCR:
        def recognize_page(self, *, pdf_path, tenant_id, document_id, page_number):
            return type("R", (), {"text": f"page scannee numero {page_number} lue par OCR"})()

    loaded = loaders.PdfDocumentLoader(ocr=FakeOCR()).load(pdf)
    assert loaded.metadata["ocr_pages"] == [1, 3]
    assert loaded.content.index("numero 1") < loaded.content.index("deja present") < loaded.content.index("numero 3")


def test_parallel_embedding_batches_keep_order():
    class Provider:
        def embed_batch(self, texts):
            return [[float(t.split()[-1])] for t in texts]

    texts = [f"chunk {i}" for i in range(500)]
    assert _embed_all(Provider(), texts) == [[float(i)] for i in range(500)]
