import subprocess
from pathlib import Path


from rkjo_kernel.rag import loaders
from rkjo_kernel.rag.ingestion import _embed_all


def _make_pdf(path: Path, pages: list[str]) -> None:
    """Write a minimal text PDF (one Helvetica line per page, none if empty)."""

    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET" if text else ""
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content_ref = len(objects)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                       f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_ref} 0 R >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)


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
