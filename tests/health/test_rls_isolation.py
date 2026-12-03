"""Negative isolation tests for the health schema (S1-04).

These tests run the application as a restricted role (not superuser, no
BYPASSRLS), because superusers and BYPASSRLS roles ignore row level security
and would make every assertion below pass for the wrong reason.
"""

import os
import uuid

import psycopg
import pytest

from rkjo_health.rls import (
    APP_ROLE,
    apply_migrations,
    scoped_transaction,
)

DATABASE_URL = (
    os.getenv("RKJO_TEST_DATABASE_URL")
    or os.getenv("RKJO_DATABASE_URL")
    or "postgresql://rkjo:rkjo_password@localhost:5432/rkjo_test"
)


@pytest.fixture(scope="module")
def admin_url():
    try:
        with psycopg.connect(DATABASE_URL) as connection:
            connection.execute("SELECT 1")
    except psycopg.OperationalError:
        if os.getenv("RKJO_REQUIRE_DB_TESTS") == "1":
            pytest.fail("PostgreSQL required but unavailable.")
        pytest.skip("PostgreSQL is unavailable.")

    with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
        apply_migrations(admin)
    return DATABASE_URL


@pytest.fixture()
def tenants(admin_url):
    """Two tenants, two patients each, created by the admin role."""
    suffix = uuid.uuid4().hex[:8]
    data = {
        "a": f"tenant-a-{suffix}",
        "b": f"tenant-b-{suffix}",
    }
    with psycopg.connect(admin_url, autocommit=True) as admin:
        for key, tenant in data.items():
            for patient in ("p1", "p2"):
                admin.execute(
                    "INSERT INTO health_patient "
                    "(tenant_id, patient_id, display_ref) "
                    "VALUES (%s, %s, %s)",
                    (tenant, patient, f"{key}-{patient}"),
                )
    yield data
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(
            "DELETE FROM health_patient WHERE tenant_id = ANY(%s)",
            (list(data.values()),),
        )


@pytest.fixture()
def app(admin_url):
    with psycopg.connect(admin_url) as connection:
        yield connection


def _refs(connection):
    return sorted(
        row[0]
        for row in connection.execute(
            "SELECT display_ref FROM health_patient"
        )
    )


def test_app_role_cannot_bypass_rls(app):
    with scoped_transaction(app, "any-tenant"):
        row = app.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles "
            "WHERE rolname = current_user"
        ).fetchone()
        assert row == (False, False)
        assert (
            app.execute("SELECT current_user").fetchone()[0]
            == APP_ROLE
        )


def test_tenant_a_reads_only_its_own_rows(app, tenants):
    with scoped_transaction(app, tenants["a"]):
        assert _refs(app) == ["a-p1", "a-p2"]
    with scoped_transaction(app, tenants["b"]):
        assert _refs(app) == ["b-p1", "b-p2"]


def test_unknown_tenant_reads_nothing(app, tenants):
    with scoped_transaction(app, "unknown-tenant"):
        assert _refs(app) == []


def test_no_session_context_reads_nothing(app, tenants):
    app.execute(f"SET LOCAL ROLE {APP_ROLE}")
    assert _refs(app) == []
    app.rollback()


def test_empty_tenant_context_reads_nothing(app, tenants):
    app.execute(f"SET LOCAL ROLE {APP_ROLE}")
    app.execute("SELECT set_config('rkjo.tenant_id', '', true)")
    assert _refs(app) == []
    app.rollback()


def test_patient_context_hides_other_patients_of_same_tenant(
    app, tenants
):
    with scoped_transaction(app, tenants["a"], patient_id="p1"):
        assert _refs(app) == ["a-p1"]


def test_patient_context_cannot_reach_other_tenant(app, tenants):
    with scoped_transaction(app, tenants["a"], patient_id="p1"):
        rows = app.execute(
            "SELECT count(*) FROM health_patient "
            "WHERE tenant_id = %s",
            (tenants["b"],),
        ).fetchone()
        assert rows[0] == 0


def test_insert_for_another_tenant_is_rejected(app, tenants):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, tenants["a"]):
            app.execute(
                "INSERT INTO health_patient "
                "(tenant_id, patient_id, display_ref) "
                "VALUES (%s, 'px', 'forged')",
                (tenants["b"],),
            )


def test_insert_for_another_patient_is_rejected(app, tenants):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(
            app, tenants["a"], patient_id="p1"
        ):
            app.execute(
                "INSERT INTO health_patient "
                "(tenant_id, patient_id, display_ref) "
                "VALUES (%s, 'p9', 'forged')",
                (tenants["a"],),
            )


def test_cross_tenant_update_and_delete_touch_zero_rows(
    app, tenants
):
    with scoped_transaction(app, tenants["a"]):
        updated = app.execute(
            "UPDATE health_patient SET display_ref = 'hijack' "
            "WHERE tenant_id = %s",
            (tenants["b"],),
        )
        assert updated.rowcount == 0
        deleted = app.execute(
            "DELETE FROM health_patient WHERE tenant_id = %s",
            (tenants["b"],),
        )
        assert deleted.rowcount == 0
    with scoped_transaction(app, tenants["b"]):
        assert _refs(app) == ["b-p1", "b-p2"]


def test_context_does_not_leak_after_transaction_on_same_connection(
    app, tenants
):
    with scoped_transaction(app, tenants["a"]):
        assert _refs(app) == ["a-p1", "a-p2"]
    # Same pooled connection, new transaction, no context applied.
    app.execute(f"SET LOCAL ROLE {APP_ROLE}")
    assert _refs(app) == []
    app.rollback()


def test_every_health_table_has_forced_rls_and_a_policy(admin_url):
    with psycopg.connect(admin_url) as admin:
        tables = admin.execute(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
            "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind = 'r' AND n.nspname = 'public' "
            "AND c.relname LIKE 'health\\_%'"
        ).fetchall()
    assert tables, "no health_* tables found"
    for name, enabled, forced, policies in tables:
        assert enabled, f"{name}: RLS not enabled"
        assert forced, f"{name}: RLS not forced"
        assert policies >= 1, f"{name}: no policy"
