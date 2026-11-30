import sys
import types
from contextlib import contextmanager
from dataclasses import dataclass, field

import pytest

from rkjo_kernel.harness import AgentCatalog, AgentRunner, AgentSpec, InMemoryHarnessStateStore, tool
from rkjo_kernel.harness.ask_engine import AgentApprovalRequired, HarnessAskEngine
from rkjo_kernel.harness.builtin_tools import search_documents_tool
from rkjo_kernel.tools.approval import InMemoryToolApprovalStore, ToolApprovalService

from tests.kernel.harness._scripted_llm import ScriptedLLM, call


@dataclass(frozen=True)
class AskMessage:
    role: str
    content: str


@dataclass(frozen=True)
class AskSource:
    citation: int
    document_id: str
    chunk_id: str
    score: float
    page_number: int | None = None
    filename: str | None = None
    excerpt: str | None = None


@dataclass(frozen=True)
class AskResponse:
    answer: str
    conversation_id: str
    sources: tuple = ()
    tool_calls: tuple = ()
    usage: dict | None = None


@dataclass(frozen=True)
class AskRequest:
    tenant_id: str
    subject: str
    messages: tuple
    app_id: str | None = None
    conversation_id: str | None = None
    limit: int = 5
    metadata_filters: dict = field(default_factory=dict)
    request_id: str = "req-1"


@pytest.fixture(autouse=True)
def public_api_contract(monkeypatch):
    module = types.ModuleType("rkjo_kernel.public_api.ask")
    module.AskResponse, module.AskSource = AskResponse, AskSource
    package = types.ModuleType("rkjo_kernel.public_api")
    monkeypatch.setitem(sys.modules, "rkjo_kernel.public_api", package)
    monkeypatch.setitem(sys.modules, "rkjo_kernel.public_api.ask", module)


class FakeSearch:
    def __init__(self):
        self.calls = []

    def search(self, query, *, limit, filters):
        self.calls.append((query, limit, filters.metadata))
        hit = types.SimpleNamespace(document_id="doc-1", chunk_id="chunk-9", content="Le ciel est bleu.", score=0.91, metadata={"page_number": 3})
        return types.SimpleNamespace(results=[hit])


def engine_for(turns, agents, approvals=None):
    llm = ScriptedLLM(turns)
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), catalog=AgentCatalog(agents), approval_service=approvals)

    @contextmanager
    def factory():
        yield runner

    return HarnessAskEngine(runner_factory=factory, agent=agents[0].name), llm


def test_ask_returns_answer_sources_tool_calls_and_usage():
    search = FakeSearch()
    agent = AgentSpec(name="assistant", instructions="x", tools=(search_documents_tool(search),))
    engine, llm = engine_for([[call("search_documents", "c1", query="ciel", limit=5)], "Il est bleu [1]."], [agent])

    response = engine.ask(AskRequest(
        tenant_id="Tenant-A", subject="alice", conversation_id="conv-1", limit=3,
        metadata_filters={"lang": "fr", "tenant_id": "evil"},
        messages=(AskMessage("user", "Bonjour"), AskMessage("assistant", "Salut"), AskMessage("user", "Couleur du ciel ?")),
    ))

    assert response.answer == "Il est bleu [1]."
    assert response.conversation_id == "conv-1"
    assert response.sources == (AskSource(1, "doc-1", "chunk-9", 0.91, 3, excerpt="Le ciel est bleu."),)
    assert response.tool_calls[0]["name"] == "search_documents"
    assert response.usage["total_tokens"] == 30 and response.usage["steps"] == 2
    # tenant is forced from the authenticated request, filters/limit flow through
    assert search.calls == [("ciel", 3, {"lang": "fr", "tenant_id": "Tenant-A"})]
    assert [m.role for m in llm.requests[0].messages] == ["system", "user", "assistant", "user"]
    assert llm.contexts[0].user_id == "alice"


def test_ask_requires_tenant_and_user_last():
    engine, _ = engine_for([], [AgentSpec(name="assistant", instructions="x")])
    with pytest.raises(PermissionError):
        engine.ask(AskRequest(tenant_id="", subject="a", messages=(AskMessage("user", "x"),)))
    with pytest.raises(ValueError):
        engine.ask(AskRequest(tenant_id="t", subject="a", messages=(AskMessage("assistant", "x"),)))


def test_ask_surfaces_pending_approval():
    @tool(requires_approval=True)
    def order(item: str) -> str:
        """Order."""
        return "ok"

    approvals = ToolApprovalService(InMemoryToolApprovalStore())
    engine, _ = engine_for([[call("order", "c1", item="pizza")]], [AgentSpec(name="assistant", instructions="x", tools=(order,))], approvals)
    with pytest.raises(AgentApprovalRequired) as info:
        engine.ask(AskRequest(tenant_id="t", subject="a", messages=(AskMessage("user", "commande"),)))
    assert info.value.run_id and info.value.approval_id and info.value.tool_name == "order"
