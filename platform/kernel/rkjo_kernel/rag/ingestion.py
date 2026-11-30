from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from rkjo_kernel.rag.deduplication import DocumentHashRegistry
from rkjo_kernel.rag.hashing import compute_content_hash
from rkjo_kernel.rag.ingestion_models import (
    IngestionResult,
    PreparedChunk,
    PreparedIngestion,
)
from rkjo_kernel.rag.loaders import CompositeDocumentLoader
from rkjo_kernel.rag.models import Document
from rkjo_kernel.rag.privacy import (
    DocumentSanitizer,
    NoOpDocumentSanitizer,
)
from rkjo_kernel.rag.retriever import Retriever



def _logger() -> logging.Logger:
    from rkjo_kernel.logging.logger import get_logger

    return get_logger("rkjo.rag.ingestion")


class DocumentIngestionPipeline:

    def __init__(
        self,
        *,
        loader: CompositeDocumentLoader,
        retriever: Retriever,
        hash_registry: DocumentHashRegistry,
        sanitizer: DocumentSanitizer | None = None,
    ) -> None:
        self.loader = loader
        self.retriever = retriever
        self.hash_registry = hash_registry
        self.sanitizer = (
            sanitizer
            or NoOpDocumentSanitizer()
        )

    def prepare_file(
        self,
        path: str | Path,
        *,
        document_id: str | None = None,
        metadata: dict | None = None,
    ) -> PreparedIngestion:
        """Prepare sanitized chunks and embeddings without DB writes."""

        started = perf_counter()
        loaded = self.loader.load(path)
        loaded_at = perf_counter()

        sanitized = self.sanitizer.sanitize(
            loaded.content
        )

        if not sanitized.content.strip():
            raise ValueError(
                "Sanitization removed all document content."
            )

        content_hash = compute_content_hash(
            sanitized.content
        )

        resolved_document_id = (
            document_id
            or str(uuid4())
        )

        merged_metadata = {
            **loaded.metadata,
            **(metadata or {}),
            "source_path": str(
                loaded.source_path
            ),
            "source_type": loaded.source_type,
            "content_hash": content_hash,
            "sanitization_mode": (
                sanitized.mode.value
            ),
            "pii_detection_count": (
                sanitized.detection_count
            ),
            "pii_categories": list(
                sanitized.categories
            ),
        }

        document = Document(
            document_id=resolved_document_id,
            content=sanitized.content,
            metadata=merged_metadata,
        )

        chunks = self.retriever.chunker.split(
            document
        )
        chunked_at = perf_counter()

        # Every embedding is computed BEFORE any persistent
        # modification is allowed to happen. Providers that support it
        # embed in batches: a long document (e.g. a whole code) has
        # thousands of chunks and one call per chunk takes minutes.
        embeddings = _embed_all(
            self.retriever.embedding_provider,
            [chunk.content for chunk in chunks],
        )

        _logger().info(
            "ingestion.prepared chars=%d pages=%s ocr_pages=%d chunks=%d load_ms=%d sanitize_chunk_ms=%d embed_ms=%d",
            len(sanitized.content), loaded.metadata.get("page_count"), len(loaded.metadata.get("ocr_pages") or ()),
            len(chunks), (loaded_at - started) * 1000, (chunked_at - loaded_at) * 1000,
            (perf_counter() - chunked_at) * 1000,
        )

        prepared_chunks = [
            PreparedChunk(
                chunk=chunk,
                embedding=tuple(float(value) for value in embedding),
            )
            for chunk, embedding in zip(chunks, embeddings, strict=True)
        ]

        return PreparedIngestion(
            document_id=resolved_document_id,
            content_hash=content_hash,
            chunks=tuple(prepared_chunks),
        )

    def ingest_file(
        self,
        path: str | Path,
        *,
        document_id: str | None = None,
        metadata: dict | None = None,
    ) -> IngestionResult:
        prepared = self.prepare_file(
            path,
            document_id=document_id,
            metadata=metadata,
        )

        if self.hash_registry.contains(
            prepared.content_hash
        ):
            return IngestionResult(
                document_id=prepared.document_id,
                content_hash=prepared.content_hash,
                chunk_count=0,
                duplicate=True,
            )

        store = self.retriever.vector_store
        add_many = getattr(store, "add_many", None)
        if callable(add_many):
            add_many(
                [
                    (prepared_chunk.chunk, list(prepared_chunk.embedding))
                    for prepared_chunk in prepared.chunks
                ]
            )
        else:
            for prepared_chunk in prepared.chunks:
                store.add(
                    chunk=prepared_chunk.chunk,
                    embedding=list(prepared_chunk.embedding),
                )

        self.hash_registry.register(
            content_hash=prepared.content_hash,
            document_id=prepared.document_id,
        )

        return IngestionResult(
            document_id=prepared.document_id,
            content_hash=prepared.content_hash,
            chunk_count=prepared.chunk_count,
            duplicate=False,
        )


EMBEDDING_BATCH_SIZE = 96
EMBEDDING_CONCURRENCY = 4


def _embed_all(provider, texts: list[str]) -> list[list[float]]:
    embed_batch = getattr(provider, "embed_batch", None)
    if not callable(embed_batch):
        return [provider.embed(text) for text in texts]
    batches = [texts[start:start + EMBEDDING_BATCH_SIZE] for start in range(0, len(texts), EMBEDDING_BATCH_SIZE)]

    def run(batch: list[str]) -> list[list[float]]:
        result = embed_batch(batch)
        if len(result) != len(batch):
            raise RuntimeError("Embedding provider returned an unexpected number of vectors.")
        return result

    # Batches are network-bound: a few in flight at once, results kept in order.
    if len(batches) == 1:
        return run(batches[0])
    with ThreadPoolExecutor(max_workers=min(EMBEDDING_CONCURRENCY, len(batches))) as pool:
        return [vector for result in pool.map(run, batches) for vector in result]
