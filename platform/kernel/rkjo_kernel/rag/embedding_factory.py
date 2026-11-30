"""Embedding provider configuration and factory."""

from __future__ import annotations

import os
import re

from rkjo_kernel.rag.embedding import (
    DeterministicEmbeddingProvider,
    EmbeddingProvider,
)
from rkjo_kernel.rag.openai_embedding import (
    OpenAIEmbeddingProvider,
)
from rkjo_kernel.rag.embedding_space import (
    EmbeddingSpace,
)


def get_embedding_dimensions() -> int:
    raw = os.getenv(
        "RKJO_EMBEDDING_DIMENSIONS",
        "16",
    )

    try:
        dimensions = int(raw)
    except ValueError as exc:
        raise RuntimeError(
            "RKJO_EMBEDDING_DIMENSIONS "
            "must be an integer."
        ) from exc

    if dimensions <= 0:
        raise RuntimeError(
            "RKJO_EMBEDDING_DIMENSIONS "
            "must be greater than 0."
        )

    return dimensions



def get_embedding_space() -> EmbeddingSpace:
    """Return the configured embedding-space identity."""

    provider = os.getenv(
        "RKJO_EMBEDDING_PROVIDER",
        "deterministic",
    ).strip().lower()

    dimensions = get_embedding_dimensions()

    if provider == "deterministic":
        model = os.getenv(
            "RKJO_EMBEDDING_MODEL",
            "deterministic-v1",
        ).strip()

        if not model:
            model = "deterministic-v1"

        return EmbeddingSpace(
            provider="deterministic",
            model=model,
            dimensions=dimensions,
        )

    if provider == "openai":
        model = os.getenv(
            "RKJO_EMBEDDING_MODEL",
            "text-embedding-3-small",
        ).strip()

        if not model:
            raise RuntimeError(
                "RKJO_EMBEDDING_MODEL must not be empty."
            )

        return EmbeddingSpace(
            provider="openai",
            model=model,
            dimensions=dimensions,
        )

    raise RuntimeError(
        "Unsupported RKJO_EMBEDDING_PROVIDER: "
        f"{provider}"
    )

def build_embedding_provider() -> EmbeddingProvider:
    provider = os.getenv(
        "RKJO_EMBEDDING_PROVIDER",
        "deterministic",
    ).strip().lower()

    dimensions = (
        get_embedding_dimensions()
    )

    if provider == "deterministic":
        return (
            DeterministicEmbeddingProvider(
                dimensions=dimensions
            )
        )

    if provider == "openai":
        api_key = os.getenv(
            "OPENAI_API_KEY",
            "",
        ).strip()

        if not api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is required "
                "when RKJO_EMBEDDING_PROVIDER=openai."
            )

        model = os.getenv(
            "RKJO_EMBEDDING_MODEL",
            "text-embedding-3-small",
        ).strip()

        timeout = float(
            os.getenv(
                "RKJO_EMBEDDING_TIMEOUT_SECONDS",
                "10",
            )
        )

        retries = int(
            os.getenv(
                "RKJO_EMBEDDING_MAX_RETRIES",
                "2",
            )
        )

        return OpenAIEmbeddingProvider(
            api_key=api_key,
            model=model,
            dimensions=dimensions,
            timeout_seconds=timeout,
            max_retries=retries,
        )

    raise RuntimeError(
        "Unsupported RKJO_EMBEDDING_PROVIDER: "
        f"{provider}"
    )


_TABLE_PREFIX = re.compile(r"^[a-z][a-z0-9_]{0,30}$")


def rag_table(name: str) -> str:
    """Name of a RAG table, under ``RKJO_RAG_TABLE_PREFIX`` (default ``rag``).

    Vectors live in ``vector(N)`` columns, so moving to another embedding
    model or dimension needs fresh tables. A new prefix gives a clean set
    beside the old one, which stays untouched.
    """

    prefix = (os.getenv("RKJO_RAG_TABLE_PREFIX") or "rag").strip().lower()
    if not _TABLE_PREFIX.match(prefix):
        raise RuntimeError("RKJO_RAG_TABLE_PREFIX must be lowercase letters, digits or underscores.")
    return f"{prefix}_{name}"
