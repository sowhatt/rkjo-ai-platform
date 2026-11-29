"""Ask engines behind ``/v1/ask`` and ``/v1/chat``."""

from __future__ import annotations

from rkjo_kernel.public_api.ask import (
    HARNESS_FACTORY,
    AskEngine,
    AskRequest,
    AskResponse,
    AskSource,
    configured_engine_name,
    load_factory,
)


class RagAskEngine:
    """Grounded single-turn answering over the tenant's documents.

    It answers the latest user message; earlier turns are ignored (the harness
    engine is the one that carries a conversation).
    """

    def ask(self, request: AskRequest) -> AskResponse:
        from rkjo_api.dependencies import get_metrics_registry, get_rag_search_service
        from rkjo_kernel.composition import build_answering_service, build_platform_kernel
        from rkjo_kernel.logging.logger import get_logger
        from rkjo_kernel.mission.execution_context import ExecutionContext
        from rkjo_kernel.rag.observability import RAGObserver
        from rkjo_kernel.rag.retrieval_filters import RetrievalFilters

        filters = RetrievalFilters(metadata={**request.metadata_filters, "tenant_id": request.tenant_id})
        kernel = build_platform_kernel()
        kernel.start()
        try:
            service = build_answering_service(
                kernel,
                search_service=get_rag_search_service(),
                observer=RAGObserver(metrics=get_metrics_registry(), logger=get_logger("rkjo.rag")),
            )
            result = service.answer(
                request.question,
                limit=request.limit,
                filters=filters,
                execution_context=ExecutionContext(
                    mission_id=request.request_id,
                    tenant_id=request.tenant_id,
                    user_id=request.subject,
                    request_id=request.request_id,
                ),
            )
        finally:
            kernel.stop()
        return AskResponse(
            answer=result.answer,
            conversation_id=request.conversation_id or request.request_id,
            sources=tuple(
                AskSource(citation=s.citation, document_id=s.document_id, chunk_id=s.chunk_id, score=s.score,
                          page_number=getattr(s, "page_number", None), filename=getattr(s, "filename", None),
                          excerpt=getattr(s, "excerpt", None))
                for s in result.sources
            ),
        )


def get_ask_engine() -> AskEngine:
    """FastAPI dependency: the engine selected by ``RKJO_ASK_ENGINE``."""
    if configured_engine_name() == "harness":
        return load_factory(HARNESS_FACTORY)()
    return RagAskEngine()
