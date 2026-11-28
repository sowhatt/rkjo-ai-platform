"""App keys under the distributed security authority: deny until an operator grants."""

import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from rkjo_api.main import app
from rkjo_api.v1.stores import get_api_app_store
from rkjo_kernel.public_api.apps import PostgresApiAppStore
from rkjo_kernel.security.authority import PostgreSQLSecurityAuthority
from rkjo_kernel.security.migrations import apply_authority_migrations

DATABASE_URL = os.getenv("RKJO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="RKJO_TEST_DATABASE_URL is required")


@pytest.fixture
def scoped_db():
    schema = f"auth_{uuid4().hex[:10]}"
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
    url = make_conninfo(DATABASE_URL, options=f"-c search_path={schema}")
    with psycopg.connect(url) as conn:
        apply_authority_migrations(conn)
    yield url
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute(f"DROP SCHEMA {schema} CASCADE")


def test_app_key_needs_operator_grant_per_role(scoped_db, monkeypatch):
    from scripts.rkjo_apps import _grant

    monkeypatch.setenv("RKJO_DATABASE_URL", scoped_db)
    monkeypatch.setenv("RKJO_SECURITY_AUTHORITY_DATABASE_URL", scoped_db)
    store = PostgresApiAppStore(scoped_db)
    store.initialize_schema()
    created = store.create_app(name="campus", tenant_id="app-campus")
    viewer = {"X-API-Key": store.issue_key(created.app_id, role="viewer").secret}
    operator = {"X-API-Key": store.issue_key(created.app_id, role="operator").secret}

    previous = app.state.security_authority
    app.state.security_authority = PostgreSQLSecurityAuthority(scoped_db)
    app.dependency_overrides[get_api_app_store] = lambda: store
    try:
        with TestClient(app) as client:
            assert client.get("/v1/me", headers=viewer).status_code == 403
            _grant(created.app_id, "viewer", enabled=True)
            assert client.get("/v1/me", headers=viewer).status_code == 200
            # Granting viewer does not admit the operator key of the same app.
            assert client.get("/v1/me", headers=operator).status_code == 403
            _grant(created.app_id, "viewer", enabled=False)
            assert client.get("/v1/me", headers=viewer).status_code == 403
    finally:
        app.state.security_authority = previous
        app.dependency_overrides.pop(get_api_app_store, None)
