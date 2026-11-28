"""The Python SDK, end to end against the real /v1 app (in-memory stores)."""

import time

import pytest
from fastapi.testclient import TestClient

from rkjo import ApprovalRequired, AuthenticationError, NotFound, PermissionDenied, Rkjo, verify_webhook
from rkjo.webhooks import InvalidSignature
from rkjo_api.main import app
from rkjo_kernel.public_api.webhooks import sign

from tests.api.test_v1_public_api import STEPS, stores  # noqa: F401  (fixture)


@pytest.fixture
def http(stores):  # noqa: F811
    with TestClient(app) as client:
        yield client


def sdk(http, key):
    return Rkjo(key, base_url="http://testserver", client=http)


def test_admin_bootstraps_an_app_and_the_app_uses_rkjo(http, stores, monkeypatch):  # noqa: F811
    monkeypatch.setenv("RKJO_PLATFORM_ADMIN_TENANT", "tenant-a")
    monkeypatch.setenv("RKJO_WEBHOOK_ALLOW_PRIVATE", "1")
    admin = sdk(http, "rkjo-admin-key")
    created = admin.create_app("Campus")
    assert created.tenant_id == "app-campus"
    key = admin.create_key(created.app_id, role="operator")
    assert key.secret.startswith("rk_")

    rkjo = sdk(http, key.secret)
    assert rkjo.me()["tenant_id"] == "app-campus"

    answer = rkjo.ask("Bonjour ?")
    assert str(answer) == "echo: Bonjour ?" and answer.sources[0].document_id == "d1"
    assert rkjo.chat([{"role": "user", "content": "x"}], conversation_id="c").conversation_id == "c"

    doc = rkjo.upload_document(b"hello", filename="a.txt", metadata={"lang": "fr"})
    assert doc.document_id == "doc-1" and doc.duplicate is False
    assert [d.document_id for d in rkjo.list_documents()[0]] == ["d1"]

    hook = rkjo.create_webhook("https://hooks.example/rkjo", ["workflow.run.completed"])
    assert hook.secret and [w.webhook_id for w in rkjo.list_webhooks()] == [hook.webhook_id]

    # App admins only manage their own tenant: publish a template there.
    app_admin = sdk(http, admin.create_key(created.app_id, role="admin").secret)
    app_admin.put_workflow("onboarding", STEPS)
    assert [w["name"] for w in rkjo.list_workflows()] == ["onboarding"]
    run = rkjo.run_workflow("onboarding", {"student": "s-1"})
    assert run.status == "running" and not run.done
    assert rkjo.get_run(run.id).id == run.id

    admin.revoke_key(created.app_id, key.key_id)
    with pytest.raises(AuthenticationError):
        rkjo.me()


def test_errors_are_typed(http, stores):  # noqa: F811
    viewer_app = stores["apps"].create_app(name="v", tenant_id="app-v")
    viewer = sdk(http, stores["apps"].issue_key(viewer_app.app_id, role="viewer").secret)
    with pytest.raises(PermissionDenied):
        viewer.upload_document(b"x", filename="x.txt")
    with pytest.raises(NotFound):
        viewer.get_run("missing")
    error = PermissionError("wait")
    error.run_id, error.approval_id = "r", "a"
    stores["ask"].error = error
    with pytest.raises(ApprovalRequired) as caught:
        viewer.ask("q")
    assert caught.value.approval_id == "a"


def test_verify_webhook():
    body = b'{"type":"webhook.test"}'
    now = int(time.time())
    headers = {"x-rkjo-timestamp": str(now), "x-rkjo-signature": sign("whsec_1", now, body)}
    assert verify_webhook("whsec_1", body, headers)["type"] == "webhook.test"
    with pytest.raises(InvalidSignature):
        verify_webhook("whsec_2", body, headers)
    with pytest.raises(InvalidSignature):
        verify_webhook("whsec_1", body, headers, now=now + 3600)
