"""Strict mode: sensitive verticals must never retrieve without a tenant."""

import pytest

from rkjo_kernel.mission.execution_context import ExecutionContext
from rkjo_kernel.rag.rag_answering import RAGAnsweringService
from rkjo_kernel.rag.semantic_search import SemanticSearchResponse


class RecordingSearch:
    def __init__(self):
        self.calls = []

    def search(self, query, *, limit=5, filters=None):
        self.calls.append(filters)
        return SemanticSearchResponse(
            sanitized_query=query, result_count=0, results=[]
        )


class NeverCalledGenerator:
    def generate(self, *, question, context):
        raise AssertionError("no retrieval result, no generation")


def _service(search, **kwargs):
    return RAGAnsweringService(
        search_service=search, generator=NeverCalledGenerator(), **kwargs
    )


def test_strict_mode_refuses_call_without_context_and_never_searches():
    search = RecordingSearch()
    service = _service(search, require_execution_context=True)
    with pytest.raises(ValueError, match="Execution context required"):
        service.answer("question")
    assert search.calls == []


def test_strict_mode_rejects_context_without_tenant():
    search = RecordingSearch()
    service = _service(search, require_execution_context=True)
    with pytest.raises(ValueError, match="Tenant required"):
        service.answer(
            "question", execution_context=ExecutionContext(mission_id="m1")
        )
    assert search.calls == []


def test_strict_mode_scopes_search_to_the_tenant():
    search = RecordingSearch()
    service = _service(search, require_execution_context=True)
    service.answer(
        "question",
        execution_context=ExecutionContext(mission_id="m1", tenant_id="t1"),
    )
    assert search.calls[0].metadata == {"tenant_id": "t1"}


def test_default_mode_is_unchanged_for_other_verticals():
    search = RecordingSearch()
    _service(search).answer("question")
    assert search.calls == [None]
