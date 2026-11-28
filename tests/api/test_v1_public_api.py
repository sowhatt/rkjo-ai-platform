"""Public /v1 API: app keys, tenancy, ask, documents, workflows, webhooks."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from rkjo_api.dependencies import (
    get_async_dispatcher,
    get_rag_ingestion_pipeline,
    get_workflow_agent_router,
    get_workflow_engine,
    get_workflow_uow_factory,
)
from rkjo_api.main import app
from rkjo_api.v1.engines import get_ask_engine
from rkjo_api.v1.stores import (
    get_api_app_store,
    get_document_catalog,
    get_run_catalog,
    get_webhook_store,
    get_workflow_template_store,
)
from rkjo_kernel.public_api.apps import InMemoryApiAppStore
from rkjo_kernel.public_api.ask import AskResponse, AskSource
from rkjo_kernel.public_api.documents import DocumentSummary
from rkjo_kernel.public_api.webhooks import InMemoryWebhookStore
from rkjo_kernel.public_api.workflow_templates import InMemoryWorkflowTemplateStore
from rkjo_kernel.registry.descriptor import AgentDescriptor, AgentStatus
from rkjo_kernel.registry.registry import AgentRegistry
from rkjo_kernel.services.registry_service import RegistryService
from rkjo_kernel.workflow.agent_routing import WorkflowAgentRouter
from rkjo_kernel.workflow.async_dispatch import AsyncWorkflowDispatcher
from rkjo_kernel.workflow.engine import WorkflowEngine
from rkjo_kernel.workflow.in_memory_unit_of_work import InMemoryWorkflowUnitOfWork

ADMIN = {"X-API-Key": "rkjo-admin-key"}  # env admin key bound to tenant-a (conftest)


class FakeAskEngine:
    def __init__(self):
        self.requests = []
        self.error = None

    def ask(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return AskResponse(answer=f"echo: {request.question}", conversation_id=request.conversation_id or "c-1",
                           sources=(AskSource(citation=1, document_id="d1", chunk_id="c1", score=0.9),),
                           usage={"total_tokens": 3})


class FakeCatalog:
    def __init__(self):
        self.calls = []

    def list(self, tenant_id, *, limit, cursor, **kwargs):
        self.calls.append((tenant_id, limit, cursor, kwargs))
        return [DocumentSummary(document_id="d1", filename="a.txt", content_hash="h", chunk_count=2,
                                created_at=datetime(2026, 11, 1, tzinfo=timezone.utc))], "next"


class FakeIngestion:
    def __init__(self):
        self.calls = []

    def ingest_file(self, path, *, document_id=None, metadata=None):
        self.calls.append((path.read_bytes(), document_id, metadata))

        class Result:
            pass

        r = Result()
        r.document_id, r.content_hash, r.chunk_count, r.duplicate = document_id or "doc-1", "hash", 1, False
        return r


class FakeEventBus:
    def publish_agent_message(self, queue_name, message):
        pass


@pytest.fixture
def stores():
    s = {
        "apps": InMemoryApiAppStore(),
        "templates": InMemoryWorkflowTemplateStore(),
        "webhooks": InMemoryWebhookStore(),
        "ask": FakeAskEngine(),
        "catalog": FakeCatalog(),
        "ingestion": FakeIngestion(),
    }
    uow = InMemoryWorkflowUnitOfWork()
    engine = WorkflowEngine(repository=uow.workflows)
    registry = RegistryService(registry=AgentRegistry())
    registry.register_agent(AgentDescriptor(name="echo.agent", display_name="Echo", product="RKJO",
                                            queue_name="echo.queue", status=AgentStatus.AVAILABLE))
    s.update(uow=uow, engine=engine)
    overrides = {
        get_api_app_store: lambda: s["apps"],
        get_workflow_template_store: lambda: s["templates"],
        get_webhook_store: lambda: s["webhooks"],
        get_ask_engine: lambda: s["ask"],
        get_document_catalog: lambda: s["catalog"],
        get_run_catalog: lambda: s["catalog"],
        get_rag_ingestion_pipeline: lambda: s["ingestion"],
        get_workflow_uow_factory: lambda: (lambda: uow),
        get_workflow_engine: lambda: engine,
        get_async_dispatcher: lambda: AsyncWorkflowDispatcher(event_bus=FakeEventBus()),
        get_workflow_agent_router: lambda: WorkflowAgentRouter(registry_service=registry),
    }
    app.dependency_overrides.update(overrides)
    yield s
    for key in overrides:
        app.dependency_overrides.pop(key, None)


@pytest.fixture
def api(stores):
    with TestClient(app) as client:
        yield client


def make_app_key(stores, *, tenant="app-campus", role="operator", name="campus"):
    created = stores["apps"].create_app(name=name, tenant_id=tenant)
    return created, {"X-API-Key": stores["apps"].issue_key(created.app_id, role=role).secret}


# ------------------------------------------------------------------ docs & auth

def test_openapi_document_is_public_and_only_describes_v1(api):
    response = api.get("/v1/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "RKJO Public API"
    assert all(path.startswith("/v1/") for path in schema["paths"])
    assert {"/v1/ask", "/v1/documents", "/v1/workflows/runs", "/v1/webhooks", "/v1/admin/apps"} <= set(schema["paths"])
    assert set(schema["components"]["securitySchemes"]) == {"APIKeyHeader", "HTTPBearer"}
    assert api.get("/v1/docs").status_code == 200


def test_v1_requires_credentials(api):
    assert api.get("/v1/me").status_code == 401
    assert api.get("/v1/me", headers={"X-API-Key": "rk_0123456789abcdef_" + "x" * 43}).status_code == 401


def test_app_key_identity_header_and_bearer(api, stores):
    created, headers = make_app_key(stores, role="viewer")
    me = api.get("/v1/me", headers=headers).json()
    assert me == {"subject": f"app:{created.app_id}", "tenant_id": "app-campus", "role": "viewer",
                  "app_id": created.app_id}
    bearer = {"Authorization": "Bearer " + headers["X-API-Key"]}
    assert api.get("/v1/me", headers=bearer).json()["app_id"] == created.app_id


def test_revoked_key_is_rejected(api, stores):
    created, headers = make_app_key(stores)
    key_id = stores["apps"].get_app(created.app_id).keys[0].key_id
    stores["apps"].revoke_key(created.app_id, key_id)
    assert api.get("/v1/me", headers=headers).status_code == 401


def test_viewer_cannot_mutate(api, stores):
    _, headers = make_app_key(stores, role="viewer")
    response = api.post("/v1/documents", headers=headers, files={"file": ("a.txt", b"hello")})
    assert response.status_code == 403
    assert api.post("/v1/webhooks", headers=headers, json={"url": "https://example.com", "events": ["webhook.test"]}).status_code == 403


def test_key_store_outage_fails_closed(api, stores):
    class Broken:
        def resolve(self, raw):
            raise RuntimeError("db down")

    app.dependency_overrides[get_api_app_store] = lambda: Broken()
    response = api.get("/v1/me", headers={"X-API-Key": "rk_0123456789abcdef_" + "x" * 43})
    assert response.status_code == 503


# ------------------------------------------------------------------ admin

def test_admin_creates_app_and_key_in_own_tenant(api, stores, monkeypatch):
    monkeypatch.delenv("RKJO_PLATFORM_ADMIN_TENANT", raising=False)
    created = api.post("/v1/admin/apps", headers=ADMIN, json={"name": "Campus Web"})
    assert created.status_code == 201
    body = created.json()
    assert body["tenant_id"] == "tenant-a" and body["keys"] == []
    assert api.post("/v1/admin/apps", headers=ADMIN, json={"name": "x", "tenant_id": "other"}).status_code == 403

    key = api.post(f"/v1/admin/apps/{body['app_id']}/keys", headers=ADMIN, json={"role": "operator"})
    assert key.status_code == 201
    secret = key.json()["secret"]
    assert secret.startswith(key.json()["prefix"] + "_")

    listed = api.get("/v1/admin/apps", headers=ADMIN).json()["items"]
    assert listed[0]["keys"][0]["prefix"] == key.json()["prefix"]
    assert "secret" not in listed[0]["keys"][0]

    assert api.get("/v1/me", headers={"X-API-Key": secret}).json()["role"] == "operator"
    revoke = api.delete(f"/v1/admin/apps/{body['app_id']}/keys/{key.json()['key_id']}", headers=ADMIN)
    assert revoke.status_code == 204
    assert api.get("/v1/me", headers={"X-API-Key": secret}).status_code == 401


def test_platform_admin_gets_dedicated_tenant_per_app(api, stores, monkeypatch):
    monkeypatch.setenv("RKJO_PLATFORM_ADMIN_TENANT", "tenant-a")
    first = api.post("/v1/admin/apps", headers=ADMIN, json={"name": "Pharma App"}).json()
    assert first["tenant_id"] == "app-pharma-app"
    explicit = api.post("/v1/admin/apps", headers=ADMIN, json={"name": "Campus", "tenant_id": "campus"}).json()
    assert explicit["tenant_id"] == "campus"
    assert len(api.get("/v1/admin/apps", headers=ADMIN).json()["items"]) == 2


def test_tenant_admin_cannot_see_other_tenant_apps(api, stores, monkeypatch):
    monkeypatch.delenv("RKJO_PLATFORM_ADMIN_TENANT", raising=False)
    other, _ = make_app_key(stores, tenant="tenant-b", name="foreign")
    assert api.get("/v1/admin/apps", headers=ADMIN).json()["items"] == []
    assert api.get(f"/v1/admin/apps/{other.app_id}", headers=ADMIN).status_code == 404
    assert api.post(f"/v1/admin/apps/{other.app_id}/keys", headers=ADMIN, json={"role": "admin"}).status_code == 404


def test_operator_app_key_cannot_use_admin(api, stores):
    _, headers = make_app_key(stores, role="operator")
    assert api.get("/v1/admin/apps", headers=headers).status_code == 403


# ------------------------------------------------------------------ ask

def test_ask_uses_authenticated_tenant(api, stores):
    created, headers = make_app_key(stores, role="viewer")
    response = api.post("/v1/ask", headers=headers, json={"question": "Bonjour ?", "filters": {"lang": "fr"}})
    assert response.status_code == 200, response.text
    assert response.json()["answer"] == "echo: Bonjour ?"
    assert response.json()["sources"][0]["document_id"] == "d1"
    request = stores["ask"].requests[0]
    assert (request.tenant_id, request.subject, request.app_id) == ("app-campus", f"app:{created.app_id}", created.app_id)
    assert request.metadata_filters == {"lang": "fr"}


def test_ask_rejects_cross_tenant_filters(api, stores):
    _, headers = make_app_key(stores, role="viewer")
    response = api.post("/v1/ask", headers=headers, json={"question": "q", "filters": {"tenant_id": "tenant-a"}})
    assert response.status_code == 403
    assert stores["ask"].requests == []


def test_chat_passes_history_and_requires_last_user_message(api, stores):
    _, headers = make_app_key(stores, role="viewer")
    messages = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}]
    response = api.post("/v1/chat", headers=headers, json={"messages": messages, "conversation_id": "conv-9"})
    assert response.status_code == 200
    assert response.json()["conversation_id"] == "conv-9"
    assert [m.role for m in stores["ask"].requests[0].messages] == ["user", "assistant", "user"]
    bad = api.post("/v1/chat", headers=headers, json={"messages": messages[:2]})
    assert bad.status_code == 422


def test_ask_maps_harness_approval_to_409(api, stores):
    _, headers = make_app_key(stores, role="viewer")
    error = PermissionError("approval")
    error.run_id, error.approval_id = "run-1", "appr-1"
    stores["ask"].error = error
    response = api.post("/v1/ask", headers=headers, json={"question": "supprime tout"})
    assert response.status_code == 409
    assert response.json()["detail"]["approval_id"] == "appr-1"


def test_ask_engine_unavailable_is_503(api, stores):
    _, headers = make_app_key(stores, role="viewer")
    stores["ask"].error = RuntimeError("no provider")
    assert api.post("/v1/ask", headers=headers, json={"question": "q"}).status_code == 503


# ------------------------------------------------------------------ documents

def test_upload_binds_tenant_and_emits_webhook(api, stores):
    _, headers = make_app_key(stores, role="operator")
    stores["webhooks"].create_endpoint(tenant_id="app-campus", app_id=None, url="https://93.184.215.14/hook",
                                       events=["document.ingested"])
    response = api.post("/v1/documents", headers=headers, files={"file": ("a.txt", b"hello")},
                        data={"metadata": '{"lang": "fr"}'})
    assert response.status_code == 201, response.text
    content, _, metadata = stores["ingestion"].calls[0]
    assert content == b"hello"
    assert metadata["tenant_id"] == "app-campus" and metadata["original_filename"] == "a.txt"
    assert stores["webhooks"].events[0]["type"] == "document.ingested"
    assert len(stores["webhooks"].deliveries) == 1


def test_upload_rejects_foreign_tenant_metadata(api, stores):
    _, headers = make_app_key(stores, role="operator")
    response = api.post("/v1/documents", headers=headers, files={"file": ("a.txt", b"x")},
                        data={"metadata": '{"tenant_id": "tenant-a"}'})
    assert response.status_code == 403
    assert stores["ingestion"].calls == []


def test_list_documents_is_tenant_scoped(api, stores):
    _, headers = make_app_key(stores, role="viewer")
    body = api.get("/v1/documents?limit=10", headers=headers).json()
    assert body["items"][0]["document_id"] == "d1" and body["next_cursor"] == "next"
    assert stores["catalog"].calls[0][:3] == ("app-campus", 10, None)


# ------------------------------------------------------------------ workflows

STEPS = [{"step_id": "s1", "name": "Echo", "agent_name": "echo.agent"}]


def test_admin_publishes_template_and_operator_runs_it(api, stores):
    created, operator = make_app_key(stores, tenant="tenant-a", role="operator")
    put = api.put("/v1/admin/workflows/onboarding", headers=ADMIN, json={"description": "d", "steps": STEPS})
    assert put.status_code == 200, put.text
    assert [w["name"] for w in api.get("/v1/workflows", headers=operator).json()["items"]] == ["onboarding"]

    run = api.post("/v1/workflows/runs", headers=operator, json={"workflow": "onboarding", "input": {"x": 1}})
    assert run.status_code == 202, run.text
    body = run.json()
    assert body["workflow"] == "onboarding" and body["status"] == "running"
    assert body["steps"] == [{"name": "Echo", "status": "running"}]
    assert len(stores["uow"].outbox.pending(limit=10)) == 1

    execution = stores["engine"].load_execution(body["id"])
    assert execution.metadata["tenant_id"] == "tenant-a"
    assert execution.metadata["user_id"] == f"app:{created.app_id}"
    assert api.get(f"/v1/workflows/runs/{body['id']}", headers=operator).json()["id"] == body["id"]


def test_runs_are_invisible_across_tenants(api, stores):
    _, operator = make_app_key(stores, tenant="tenant-a", role="operator")
    _, foreign = make_app_key(stores, tenant="tenant-b", role="operator", name="b")
    api.put("/v1/admin/workflows/onboarding", headers=ADMIN, json={"steps": STEPS})
    run_id = api.post("/v1/workflows/runs", headers=operator, json={"workflow": "onboarding"}).json()["id"]
    assert api.get(f"/v1/workflows/runs/{run_id}", headers=foreign).status_code == 404
    assert api.post("/v1/workflows/runs", headers=foreign, json={"workflow": "onboarding"}).status_code == 404


def test_template_rejects_authority_metadata(api, stores):
    steps = [{**STEPS[0], "metadata": {"tenant_id": "x"}}]
    assert api.put("/v1/admin/workflows/evil", headers=ADMIN, json={"steps": steps}).status_code == 422


# ------------------------------------------------------------------ webhooks

def test_webhook_lifecycle(api, stores, monkeypatch):
    monkeypatch.setenv("RKJO_WEBHOOK_ALLOW_PRIVATE", "1")
    _, operator = make_app_key(stores, role="operator")
    created = api.post("/v1/webhooks", headers=operator,
                       json={"url": "https://hooks.example/rkjo", "events": ["workflow.run.completed", "webhook.test"]})
    assert created.status_code == 201, created.text
    hook = created.json()
    assert hook["secret"].startswith("whsec_")
    listed = api.get("/v1/webhooks", headers=operator).json()["items"]
    assert listed[0]["webhook_id"] == hook["webhook_id"] and "secret" not in listed[0]
    assert api.post(f"/v1/webhooks/{hook['webhook_id']}/test", headers=operator).status_code == 202
    assert stores["webhooks"].deliveries[-1][1] == hook["webhook_id"]
    assert api.delete(f"/v1/webhooks/{hook['webhook_id']}", headers=operator).status_code == 204
    assert api.get("/v1/webhooks", headers=operator).json()["items"] == []


def test_webhook_rejects_private_and_plain_http_urls(api, stores, monkeypatch):
    monkeypatch.delenv("RKJO_WEBHOOK_ALLOW_PRIVATE", raising=False)
    monkeypatch.delenv("RKJO_WEBHOOK_ALLOW_HTTP", raising=False)
    _, operator = make_app_key(stores, role="operator")
    for url in ("http://93.184.215.14/x", "https://127.0.0.1/x", "https://169.254.169.254/latest", "https://10.0.0.8/"):
        response = api.post("/v1/webhooks", headers=operator, json={"url": url, "events": ["webhook.test"]})
        assert response.status_code == 422, url
    unknown = api.post("/v1/webhooks", headers=operator, json={"url": "https://93.184.215.14/", "events": ["nope"]})
    assert unknown.status_code == 422
