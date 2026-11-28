"""Real PostgreSQL tests for public API stores, catalogs and webhook delivery."""

import json
import os
from datetime import timedelta
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from rkjo_kernel.public_api.apps import AppConflict, PostgresApiAppStore
from rkjo_kernel.public_api.documents import PostgresDocumentCatalog
from rkjo_kernel.public_api.runs import PostgresRunCatalog
from rkjo_kernel.public_api.webhooks import PostgresWebhookStore, WebhookDispatcher, verify_signature
from rkjo_kernel.public_api.workflow_templates import PostgresWorkflowTemplateStore, validate_template
from rkjo_kernel.workflow.engine import WorkflowEngine
from rkjo_kernel.workflow.models.workflow_definition import WorkflowDefinition
from rkjo_kernel.workflow.models.workflow_step import WorkflowStep
from rkjo_kernel.workflow.repository.postgres import PostgreSQLWorkflowRepository

DATABASE_URL = os.getenv("RKJO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="RKJO_TEST_DATABASE_URL is required")


@pytest.fixture
def db():
    schema = f"pub_{uuid4().hex[:10]}"
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
    yield make_conninfo(DATABASE_URL, options=f"-c search_path={schema}")
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute(f"DROP SCHEMA {schema} CASCADE")


def test_app_keys_are_hashed_resolvable_and_revocable(db):
    store = PostgresApiAppStore(db)
    store.initialize_schema()
    app = store.create_app(name="campus", tenant_id="app-campus")
    with pytest.raises(AppConflict):
        store.create_app(name="campus", tenant_id="app-campus")
    issued = store.issue_key(app.app_id, role="operator")

    with psycopg.connect(db) as conn:
        stored = conn.execute("SELECT key_hash FROM rkjo_api_keys").fetchone()[0]
    assert issued.secret not in stored and stored.startswith("s1:")

    resolved = store.resolve(issued.secret)
    assert (resolved.app_id, resolved.tenant_id, resolved.role) == (app.app_id, "app-campus", "operator")
    assert store.get_app(app.app_id).keys[0].last_used_at is not None
    assert store.resolve(issued.secret[:-1] + ("A" if issued.secret[-1] != "A" else "B")) is None
    assert store.revoke_key(app.app_id, issued.key.key_id)
    assert not store.revoke_key(app.app_id, issued.key.key_id)
    assert store.resolve(issued.secret) is None
    assert [a.app_id for a in store.list_apps(tenant_id="app-campus")] == [app.app_id]
    assert store.list_apps(tenant_id="other") == []


def test_templates_round_trip(db):
    store = PostgresWorkflowTemplateStore(db)
    store.initialize_schema()
    template = validate_template(tenant_id="t", name="onboarding", description=None, version="1.0.0",
                                 steps=[{"step_id": "s1", "name": "S1", "agent_name": "a"}])
    store.put(template)
    assert store.get("t", "onboarding").to_definition().steps[0].agent_name == "a"
    assert store.get("other", "onboarding") is None
    assert store.delete("t", "onboarding") and store.list("t") == []


def test_document_catalog_lists_by_tenant_with_cursor(db):
    with psycopg.connect(db) as conn:
        conn.execute("CREATE TABLE rag_chunks (chunk_id TEXT PRIMARY KEY, document_id TEXT, metadata JSONB, "
                     "created_at TIMESTAMPTZ)")
        for i, (doc, tenant) in enumerate([("d1", "t"), ("d1", "t"), ("d2", "t"), ("d3", "other")]):
            conn.execute("INSERT INTO rag_chunks VALUES (%s, %s, %s::jsonb, NOW() + make_interval(secs => %s))",
                         (f"c{i}", doc, json.dumps({"tenant_id": tenant, "original_filename": f"{doc}.pdf",
                                                    "content_hash": f"h-{doc}"}), i))
    catalog = PostgresDocumentCatalog(db)
    first, cursor = catalog.list("t", limit=1, cursor=None)
    assert [d.document_id for d in first] == ["d2"] and cursor
    second, cursor2 = catalog.list("t", limit=1, cursor=cursor)
    assert [(d.document_id, d.chunk_count, d.filename) for d in second] == [("d1", 2, "d1.pdf")]
    assert cursor2 is None


def _execution(db, tenant):
    repository = PostgreSQLWorkflowRepository(db)
    repository.initialize_schema()
    engine = WorkflowEngine(repository=repository)
    definition = WorkflowDefinition(workflow_id="onboarding", name="Onboarding",
                                    steps=[WorkflowStep(step_id="s1", name="S1", agent_name="a")])
    execution = engine.create_execution(definition, metadata={"tenant_id": tenant})
    return engine, execution


def test_workflow_completion_is_delivered_as_signed_webhook(db, monkeypatch):
    monkeypatch.setenv("RKJO_WEBHOOK_ALLOW_PRIVATE", "1")
    store = PostgresWebhookStore(db)
    store.initialize_schema()
    endpoint = store.create_endpoint(tenant_id="t", app_id="app_1", url="https://hooks.example/rkjo",
                                     events=["workflow.run.completed"])
    engine, execution = _execution(db, "t")
    _, foreign = _execution(db, "other")
    engine.start(execution)
    engine.start_next_step(execution)
    engine.complete_current_step(execution, output={"ok": True})
    engine.complete(execution)

    received = []

    def handler(request):
        received.append(request)
        return httpx.Response(204)

    dispatcher = WebhookDispatcher(store, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert dispatcher.run_once() == {"collected": 1, "delivered": 1, "failed": 0}
    assert dispatcher.run_once() == {"collected": 0, "delivered": 0, "failed": 0}

    request = received[0]
    body = json.loads(request.content)
    assert body["type"] == "workflow.run.completed" and body["tenant_id"] == "t"
    assert body["data"]["id"] == execution.execution_id and body["data"]["output"] == {"ok": True}
    assert "tenant_id" not in json.dumps(body["data"])
    assert verify_signature(endpoint.secret, body=request.content, timestamp=request.headers["X-Rkjo-Timestamp"],
                            signature=request.headers["X-Rkjo-Signature"])
    assert not verify_signature("wrong", body=request.content, timestamp=request.headers["X-Rkjo-Timestamp"],
                                signature=request.headers["X-Rkjo-Signature"])

    runs, _ = PostgresRunCatalog(db).list("t", limit=10, cursor=None)
    assert [r["id"] for r in runs] == [execution.execution_id] and runs[0]["status"] == "completed"
    assert foreign.execution_id not in [r["id"] for r in runs]


def test_failed_delivery_is_retried_then_abandoned(db, monkeypatch):
    monkeypatch.setenv("RKJO_WEBHOOK_ALLOW_PRIVATE", "1")
    store = PostgresWebhookStore(db)
    store.initialize_schema()
    store.create_endpoint(tenant_id="t", app_id=None, url="https://hooks.example/x", events=["webhook.test"])
    event_id = store.publish(tenant_id="t", event_type="webhook.test", data={})
    assert store.publish(tenant_id="t", event_type="webhook.test", data={}, event_id=event_id) is None

    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    dispatcher = WebhookDispatcher(store, client=client, max_attempts=2)
    assert dispatcher.run_once()["failed"] == 1
    [row] = store.delivery_status(event_id)
    assert row["status"] == "pending" and row["attempts"] == 1 and row["last_status_code"] == 500

    with psycopg.connect(db) as conn:
        conn.execute("UPDATE rkjo_webhook_deliveries SET next_attempt_at = NOW() - interval '1 second'")
    assert dispatcher.run_once()["failed"] == 1
    assert store.delivery_status(event_id)[0]["status"] == "failed"


def test_claims_do_not_overlap(db, monkeypatch):
    monkeypatch.setenv("RKJO_WEBHOOK_ALLOW_PRIVATE", "1")
    store = PostgresWebhookStore(db)
    store.initialize_schema()
    store.create_endpoint(tenant_id="t", app_id=None, url="https://hooks.example/x", events=["webhook.test"])
    for _ in range(3):
        store.publish(tenant_id="t", event_type="webhook.test", data={})
    first = store.claim_due(limit=2)
    second = store.claim_due(limit=5)
    assert len(first) == 2 and len(second) == 1
    assert not {d.event_id for d in first} & {d.event_id for d in second}


def test_backoff_grows_and_caps():
    from rkjo_kernel.public_api.webhooks import backoff

    assert backoff(1) == timedelta(seconds=30) and backoff(2) == timedelta(seconds=60)
    assert backoff(30) == timedelta(hours=6)
