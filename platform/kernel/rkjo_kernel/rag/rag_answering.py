"""Grounded RAG answering orchestration."""

from __future__ import annotations

from time import perf_counter
from rkjo_kernel.mission.execution_context import ExecutionContext

from rkjo_kernel.rag.context_builder import (
    CitationContextBuilder,
)
from rkjo_kernel.rag.generation_models import (
    AnswerGenerator,
    AnswerSource,
    RAGAnswer,
)
from rkjo_kernel.rag.semantic_search import (
    SemanticSearchService,
)
from rkjo_kernel.rag.retrieval_filters import (
    RetrievalFilters,
)
from rkjo_kernel.rag.observability import (
    RAGObserver,
    RAGTiming,
)


class RAGAnsweringService:
    def __init__(
        self,
        *,
        search_service: SemanticSearchService,
        generator: AnswerGenerator,
        context_builder: CitationContextBuilder | None = None,
        observer: RAGObserver | None = None,
        preflight=None,
    ) -> None:
        self.preflight = preflight
        self.execution_context = None
        self.search_service = search_service
        self.generator = generator
        self.context_builder = (
            context_builder
            or CitationContextBuilder()
        )
        self.observer = observer

    def answer(
        self,
        question: str,
        *,
        limit: int = 5,
        filters: RetrievalFilters | None = None,
        execution_context: ExecutionContext | None = None,
    ) -> RAGAnswer:
        execution_context = execution_context or self.execution_context
        if execution_context is not None:
            tenant = execution_context.tenant_id
            if not tenant:
                raise ValueError("Tenant required for governed retrieval.")
            metadata = dict(filters.metadata) if filters else {}
            if metadata.get("tenant_id", tenant) != tenant:
                raise ValueError("Retrieval tenant conflicts with execution context.")
            filters = RetrievalFilters(metadata={**metadata, "tenant_id": tenant})
        if not question.strip():
            raise ValueError(
                "Question must not be empty."
            )

        if self.preflight is not None:
            self.preflight(execution_context)

        total_started = perf_counter()

        retrieval_started = perf_counter()

        if filters is None:
            search = self.search_service.search(
                question,
                limit=limit,
            )
        else:
            search = self.search_service.search(
                question,
                limit=limit,
                filters=filters,
            )

        retrieval_ms = int(
            (
                perf_counter()
                - retrieval_started
            )
            * 1000
        )

        if not search.results:
            result = RAGAnswer(
                answer=(
                    "The available sources do not provide "
                    "enough information to answer this question."
                ),
                sanitized_query=search.sanitized_query,
                sources=[],
            )

            self._observe(
                result=result,
                retrieval_ms=retrieval_ms,
                generation_ms=0,
                total_started=total_started,
                retrieval_result_count=0,
                top_score=None,
            )

            return result

        context = self.context_builder.build(
            search.results
        )

        if not context.results:
            return RAGAnswer(
                answer=(
                    "The available sources do not provide "
                    "enough information to answer this question."
                ),
                sanitized_query=search.sanitized_query,
                sources=[],
            )

        generation_started = perf_counter()

        extra = {"execution_context": execution_context} if execution_context is not None else {}
        answer = self.generator.generate(
            question=search.sanitized_query,
            context=context.content,
            **extra,
        )

        generation_ms = int(
            (
                perf_counter()
                - generation_started
            )
            * 1000
        )

        sources = [
            AnswerSource(
                citation=index,
                document_id=result.document_id,
                chunk_id=result.chunk_id,
                score=result.score,
                page_number=(
                    result.metadata.get('page_number')
                    if isinstance(result.metadata.get('page_number'), int)
                    and not isinstance(result.metadata.get('page_number'), bool)
                    and result.metadata.get('page_number') > 0
                    else None
                ),
                filename=source_filename(result.metadata),
                excerpt=source_excerpt(result.content),
            )
            for index, result in enumerate(
                context.results,
                start=1,
            )
        ]

        result = RAGAnswer(
            answer=answer,
            sanitized_query=search.sanitized_query,
            sources=sources,
        )

        self._observe(
            result=result,
            retrieval_ms=retrieval_ms,
            generation_ms=generation_ms,
            total_started=total_started,
            retrieval_result_count=len(
                search.results
            ),
            top_score=(
                search.results[0].score
                if search.results
                else None
            ),
        )

        return result

    def _observe(
        self,
        *,
        result: RAGAnswer,
        retrieval_ms: int,
        generation_ms: int,
        total_started: float,
        retrieval_result_count: int,
        top_score: float | None,
    ) -> None:
        if self.observer is None:
            return

        total_ms = int(
            (
                perf_counter()
                - total_started
            )
            * 1000
        )

        self.observer.record_answer(
            sanitized_query=(
                result.sanitized_query
            ),
            answer=result,
            timing=RAGTiming(
                retrieval_ms=retrieval_ms,
                generation_ms=generation_ms,
                total_ms=total_ms,
            ),
            retrieval_result_count=(
                retrieval_result_count
            ),
            top_score=top_score,
        )


SOURCE_EXCERPT_CHARACTERS = 280


def source_filename(metadata: dict | None) -> str | None:
    name = (metadata or {}).get("original_filename")
    return str(name) if isinstance(name, str) and name.strip() else None


def source_excerpt(content: str | None) -> str | None:
    text = " ".join((content or "").split())
    if not text:
        return None
    if len(text) <= SOURCE_EXCERPT_CHARACTERS:
        return text
    return text[:SOURCE_EXCERPT_CHARACTERS].rsplit(" ", 1)[0] + " …"
