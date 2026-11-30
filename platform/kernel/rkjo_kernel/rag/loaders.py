from __future__ import annotations

import os
import shutil
import subprocess
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Protocol

from pypdf import PdfReader

from rkjo_kernel.rag.ingestion_models import LoadedDocument
from rkjo_kernel.rag.normalization import normalize_text


class DocumentLoader(ABC):

    @abstractmethod
    def supports(self, path: Path) -> bool:
        raise NotImplementedError

    @abstractmethod
    def load(self, path: Path) -> LoadedDocument:
        raise NotImplementedError


class PlainTextDocumentLoader(DocumentLoader):

    SUPPORTED_SUFFIXES = {
        ".txt",
        ".md",
        ".markdown",
    }

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in self.SUPPORTED_SUFFIXES

    def load(self, path: Path) -> LoadedDocument:
        if not path.exists():
            raise FileNotFoundError(path)

        if not path.is_file():
            raise ValueError(
                "Document path must reference a file."
            )

        content = normalize_text(
            path.read_text(encoding="utf-8")
        )

        if not content:
            raise ValueError(
                "Text document contains no usable content."
            )

        return LoadedDocument(
            content=content,
            source_path=path,
            source_type=path.suffix.lower().lstrip("."),
            metadata={
                "filename": path.name,
                "suffix": path.suffix.lower(),
            },
        )


class PageOCR(Protocol):
    """Anything that can OCR one page of a PDF (see LocalTesseractPDFOCR)."""

    def recognize_page(
        self, *, pdf_path: Path, tenant_id: str,
        document_id: str, page_number: int,
    ): ...


# A page with less extractable text than this is treated as scanned.
OCR_MIN_PAGE_CHARACTERS = 20
OCR_WORKERS = max(1, min(4, os.cpu_count() or 1))
PDFTOTEXT_TIMEOUT_SECONDS = 120


def _extract_pages(path: Path) -> list[str]:
    """Text of each page. Uses poppler's pdftotext when installed (much
    faster than pypdf on long documents), else pypdf."""

    binary = shutil.which("pdftotext")
    if binary:
        try:
            completed = subprocess.run(
                [binary, "-enc", "UTF-8", str(path), "-"],
                check=True, capture_output=True, stdin=subprocess.DEVNULL,
                timeout=PDFTOTEXT_TIMEOUT_SECONDS,
            )
        except (subprocess.SubprocessError, OSError):
            pass
        else:
            pages = completed.stdout.decode("utf-8", errors="replace").split("\f")
            if pages and not pages[-1].strip():
                pages.pop()  # pdftotext ends every page with a form feed
            if pages:
                return pages
    return [page.extract_text() or "" for page in PdfReader(str(path)).pages]


class PdfDocumentLoader(DocumentLoader):
    """Extract PDF text; optionally OCR pages that have no text layer."""

    def __init__(self, ocr: PageOCR | None = None) -> None:
        self.ocr = ocr

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() == ".pdf"

    def _ocr_page(self, path: Path, page_number: int) -> str:
        if self.ocr is None:
            return ""
        try:
            # Provenance placeholders: the loader runs before the document id
            # and tenant are bound; the caller already authorised the upload.
            result = self.ocr.recognize_page(
                pdf_path=path, tenant_id="ingestion",
                document_id="pending", page_number=page_number,
            )
        except (RuntimeError, ValueError):
            return ""
        return normalize_text(result.text or "")

    def load(self, path: Path) -> LoadedDocument:
        if not path.exists():
            raise FileNotFoundError(path)

        raw_pages = _extract_pages(path)
        texts = [normalize_text(text or "") for text in raw_pages]

        # Scanned pages are OCRed in parallel: each one is a separate
        # pdftoppm + tesseract process, so a long scan is CPU-bound per page.
        ocr_pages: list[int] = []
        to_ocr = [i for i, text in enumerate(texts, start=1) if len(text) < OCR_MIN_PAGE_CHARACTERS]
        if to_ocr and self.ocr is not None:
            with ThreadPoolExecutor(max_workers=OCR_WORKERS) as pool:
                recognized = list(pool.map(lambda n: self._ocr_page(path, n), to_ocr))
            for page_number, text in zip(to_ocr, recognized, strict=True):
                if len(text) > len(texts[page_number - 1]):
                    texts[page_number - 1] = text
                    ocr_pages.append(page_number)

        pages = [text for text in texts if text]

        content = normalize_text(
            "\n\n".join(pages)
        )

        if not content:
            raise ValueError(
                "PDF contains no extractable text."
                if self.ocr is not None
                else "PDF contains no extractable text (OCR is disabled)."
            )

        metadata: dict = {
            "filename": path.name,
            "suffix": ".pdf",
            "page_count": len(raw_pages),
        }
        if ocr_pages:
            metadata["ocr_pages"] = ocr_pages

        return LoadedDocument(
            content=content,
            source_path=path,
            source_type="pdf",
            metadata=metadata,
        )


class CompositeDocumentLoader:

    def __init__(self, *, ocr: PageOCR | None = None) -> None:
        self.loaders = [
            PdfDocumentLoader(ocr=ocr),
            PlainTextDocumentLoader(),
        ]

    def load(
        self,
        path: str | Path,
    ) -> LoadedDocument:
        source = Path(path)

        for loader in self.loaders:
            if loader.supports(source):
                return loader.load(source)

        raise ValueError(
            f"Unsupported document format: {source.suffix or '<none>'}"
        )
