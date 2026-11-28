import pytest

from rkjo_kernel.public_api.apps import InMemoryApiAppStore, hash_key
from rkjo_kernel.public_api.ask import AskMessage, AskRequest, configured_engine_name, load_factory
from rkjo_kernel.public_api.webhooks import WebhookUrlError, sign, validate_webhook_url, verify_signature


def test_url_validation_uses_resolved_addresses(monkeypatch):
    monkeypatch.delenv("RKJO_WEBHOOK_ALLOW_PRIVATE", raising=False)
    assert validate_webhook_url("https://ok.example/x", resolver=lambda h: ["93.184.215.14"])
    with pytest.raises(WebhookUrlError):
        validate_webhook_url("https://rebind.example/x", resolver=lambda h: ["93.184.215.14", "10.1.2.3"])
    with pytest.raises(WebhookUrlError):
        validate_webhook_url("https://user:pw@ok.example/x", resolver=lambda h: ["93.184.215.14"])
    with pytest.raises(WebhookUrlError):
        validate_webhook_url("ftp://ok.example/x")


def test_signature_rejects_old_timestamps():
    body = b'{"a":1}'
    signature = sign("s", 1_000, body)
    assert verify_signature("s", body=body, timestamp=1_000, signature=signature, now=1_100)
    assert not verify_signature("s", body=body, timestamp=1_000, signature=signature, now=2_000)
    assert not verify_signature("s", body=b"{}", timestamp=1_000, signature=signature, now=1_000)


def test_pepper_changes_key_hash(monkeypatch):
    monkeypatch.delenv("RKJO_API_KEY_PEPPER", raising=False)
    plain = hash_key("rk_x")
    monkeypatch.setenv("RKJO_API_KEY_PEPPER", "pepper")
    assert hash_key("rk_x") != plain and hash_key("rk_x").startswith("h1:")


def test_malformed_keys_never_resolve():
    store = InMemoryApiAppStore()
    app = store.create_app(name="a", tenant_id="ta")
    key = store.issue_key(app.app_id, role="viewer").secret
    assert store.resolve(key) is not None
    for bad in ("", "rk_", key + "x" * 0 + " junk", key.replace("rk_", "rx_")):
        assert store.resolve(bad) is None


def test_ask_request_invariants():
    msg = (AskMessage("user", "q"),)
    with pytest.raises(ValueError):
        AskRequest(tenant_id="", subject="s", messages=msg, request_id="r")
    with pytest.raises(ValueError):
        AskRequest(tenant_id="t", subject="s", messages=(AskMessage("assistant", "a"),), request_id="r")
    with pytest.raises(ValueError):
        AskRequest(tenant_id="t", subject="s", messages=msg, request_id="r", metadata_filters={"tenant_id": "u"})
    with pytest.raises(ValueError):
        AskMessage("tool", "x")
    request = AskRequest(tenant_id="t", subject="s", request_id="r",
                         messages=(AskMessage("user", "a"), AskMessage("assistant", "b"), AskMessage("user", "c")))
    assert request.question == "c"


def test_engine_selection(monkeypatch):
    monkeypatch.setenv("RKJO_ASK_ENGINE", "bogus")
    with pytest.raises(RuntimeError):
        configured_engine_name()
    monkeypatch.setenv("RKJO_ASK_ENGINE", "harness")
    assert configured_engine_name() == "harness"
    with pytest.raises(RuntimeError):
        load_factory("rkjo_kernel.does_not_exist:build")
