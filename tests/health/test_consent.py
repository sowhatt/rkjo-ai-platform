"""Consent engine v0 (S1-03): purposes, policy versions, revocation, audit.

Same rules as the RLS tests: the application acts as ``rkjo_health_app``.
Any exception from the engine means access is denied (fail closed).
"""

import uuid

import psycopg
import pytest

from rkjo_health.consent.engine import (
    CONTEXT_ACCESS,
    PERSONALIZATION,
    ConsentError,
    ConsentNotFound,
    ConsentRequired,
    grant_consent,
    has_consent_in_scope,
    require_consent,
    revoke_consent,
)
from rkjo_health.rls import scoped_transaction


@pytest.fixture()
def world(admin_url):
    suffix = uuid.uuid4().hex[:8]
    a, b = f"cons-a-{suffix}", f"cons-b-{suffix}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        for tenant, patients in ((a, ("p1", "p2")), (b, ("p1",))):
            for patient in patients:
                admin.execute(
                    "INSERT INTO health_patient "
                    "(tenant_id, patient_id, display_ref) "
                    "VALUES (%s, %s, %s)",
                    (tenant, patient, f"{tenant}-{patient}"),
                )
            for purpose in (CONTEXT_ACCESS, PERSONALIZATION):
                publish_policy(admin, tenant, purpose, 1)
    yield {"a": a, "b": b, "url": admin_url}
    with psycopg.connect(admin_url, autocommit=True) as admin:
        for table in (
            "health_audit_event",
            "health_consent",
            "health_consent_policy",
            "health_patient",
        ):
            admin.execute(
                f"DELETE FROM {table} WHERE tenant_id = ANY(%s)", ([a, b],)
            )


def publish_policy(admin, tenant, purpose, version, when="now() - interval '1 day'"):
    admin.execute(
        "INSERT INTO health_consent_policy "
        "(tenant_id, purpose, version, text_sha256, effective_at) "
        f"VALUES (%s, %s, %s, %s, {when})",
        (tenant, purpose, version, "0" * 64),
    )


@pytest.fixture()
def app(world):
    with psycopg.connect(world["url"]) as connection:
        yield connection


def _grant(app, world, purpose=CONTEXT_ACCESS, tenant="a", patient="p1", version=1):
    return grant_consent(
        app,
        tenant_id=world[tenant],
        patient_id=patient,
        purpose=purpose,
        policy_version=version,
    )


def _require(app, world, purpose=CONTEXT_ACCESS, tenant="a", patient="p1"):
    require_consent(
        app, tenant_id=world[tenant], patient_id=patient, purpose=purpose
    )


def _events(world):
    with psycopg.connect(world["url"]) as admin:
        return admin.execute(
            "SELECT event_type, purpose, outcome, policy_version "
            "FROM health_audit_event WHERE tenant_id = ANY(%s) "
            "ORDER BY event_id",
            ([world["a"], world["b"]],),
        ).fetchall()


def test_grant_then_require_is_allowed(app, world):
    _grant(app, world)
    _require(app, world)


def test_no_consent_is_denied(app, world):
    with pytest.raises(ConsentRequired):
        _require(app, world)


def test_revocation_denies_the_next_access_even_from_another_connection(
    app, world
):
    consent_id = _grant(app, world)
    _require(app, world)
    with psycopg.connect(world["url"]) as other:
        revoke_consent(
            other,
            tenant_id=world["a"],
            patient_id="p1",
            consent_id=consent_id,
        )
    with pytest.raises(ConsentRequired):
        _require(app, world)


def test_consent_for_one_purpose_does_not_cover_the_other(app, world):
    _grant(app, world, purpose=PERSONALIZATION)
    _require(app, world, purpose=PERSONALIZATION)
    with pytest.raises(ConsentRequired):
        _require(app, world, purpose=CONTEXT_ACCESS)


def test_unknown_purpose_is_refused(app, world):
    with pytest.raises(ValueError):
        _grant(app, world, purpose="marketing")
    with pytest.raises(ValueError):
        _require(app, world, purpose="marketing")


def test_new_policy_version_requires_renewal(app, world):
    _grant(app, world)
    with psycopg.connect(world["url"], autocommit=True) as admin:
        publish_policy(
            admin, world["a"], CONTEXT_ACCESS, 2, "now() - interval '1 second'"
        )
    with pytest.raises(ConsentRequired):
        _require(app, world)
    with pytest.raises(ConsentError):
        _grant(app, world, version=1)
    _grant(app, world, version=2)
    _require(app, world)


def test_policy_not_yet_effective_cannot_be_granted(app, world):
    with psycopg.connect(world["url"], autocommit=True) as admin:
        publish_policy(
            admin, world["a"], CONTEXT_ACCESS, 2, "now() + interval '1 day'"
        )
    with pytest.raises(ConsentError):
        _grant(app, world, version=2)


def test_missing_policy_denies(app, world):
    with psycopg.connect(world["url"], autocommit=True) as admin:
        admin.execute(
            "DELETE FROM health_consent_policy WHERE tenant_id = %s",
            (world["a"],),
        )
    with pytest.raises(ConsentError):
        _grant(app, world)


def test_grant_is_idempotent_and_never_duplicates(app, world):
    first = _grant(app, world)
    second = _grant(app, world)
    assert first == second
    with psycopg.connect(world["url"]) as admin:
        count = admin.execute(
            "SELECT count(*) FROM health_consent WHERE tenant_id = %s",
            (world["a"],),
        ).fetchone()[0]
    assert count == 1


def test_consent_is_scoped_to_the_patient(app, world):
    _grant(app, world, patient="p1")
    with pytest.raises(ConsentRequired):
        _require(app, world, patient="p2")


def test_consent_is_scoped_to_the_tenant_for_the_same_patient_id(app, world):
    _grant(app, world, tenant="b", patient="p1")
    with pytest.raises(ConsentRequired):
        _require(app, world, tenant="a", patient="p1")


def test_missing_patient_is_denied(app, world):
    for patient in ("", "   ", None):
        with pytest.raises(ConsentRequired):
            _require(app, world, patient=patient)


def test_tenant_level_scope_never_counts_as_consent(app, world):
    _grant(app, world)
    with scoped_transaction(app, world["a"]):
        assert has_consent_in_scope(app, CONTEXT_ACCESS) is False
    with scoped_transaction(app, world["a"], patient_id="p1"):
        assert has_consent_in_scope(app, CONTEXT_ACCESS) is True
        assert has_consent_in_scope(app, PERSONALIZATION) is False


def test_another_patient_cannot_revoke_my_consent(app, world):
    consent_id = _grant(app, world, patient="p1")
    with pytest.raises(ConsentNotFound):
        revoke_consent(
            app,
            tenant_id=world["a"],
            patient_id="p2",
            consent_id=consent_id,
        )
    _require(app, world, patient="p1")


def test_double_revocation_and_unknown_id_are_not_found(app, world):
    consent_id = _grant(app, world)
    revoke_consent(
        app, tenant_id=world["a"], patient_id="p1", consent_id=consent_id
    )
    with pytest.raises(ConsentNotFound):
        revoke_consent(
            app, tenant_id=world["a"], patient_id="p1", consent_id=consent_id
        )
    with pytest.raises(ConsentNotFound):
        revoke_consent(
            app,
            tenant_id=world["a"],
            patient_id="p1",
            consent_id=uuid.uuid4(),
        )


def test_regrant_after_revocation_creates_a_new_record_and_keeps_history(
    app, world
):
    first = _grant(app, world)
    revoke_consent(
        app, tenant_id=world["a"], patient_id="p1", consent_id=first
    )
    second = _grant(app, world)
    assert second != first
    _require(app, world)
    with psycopg.connect(world["url"]) as admin:
        count = admin.execute(
            "SELECT count(*) FROM health_consent WHERE tenant_id = %s",
            (world["a"],),
        ).fetchone()[0]
    assert count == 2


# --- tampering with SQL directly as the application role -----------------


def test_app_role_cannot_delete_or_rewrite_consents(app, world):
    _grant(app, world)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, world["a"], patient_id="p1"):
            app.execute("DELETE FROM health_consent")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, world["a"], patient_id="p1"):
            app.execute("UPDATE health_consent SET policy_version = 9")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, world["a"], patient_id="p1"):
            app.execute("UPDATE health_consent SET purpose = 'personalization'")


def test_revoked_consent_cannot_be_reactivated_by_sql(app, world):
    consent_id = _grant(app, world)
    revoke_consent(
        app, tenant_id=world["a"], patient_id="p1", consent_id=consent_id
    )
    with scoped_transaction(app, world["a"], patient_id="p1"):
        result = app.execute(
            "UPDATE health_consent SET revoked_at = NULL "
            "WHERE consent_id = %s",
            (consent_id,),
        )
        assert result.rowcount == 0
    with pytest.raises(ConsentRequired):
        _require(app, world)


def test_cannot_insert_an_already_revoked_or_foreign_consent(app, world):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, world["a"], patient_id="p1"):
            app.execute(
                "INSERT INTO health_consent (tenant_id, patient_id, purpose, "
                "policy_version, revoked_at) "
                "VALUES (%s, 'p1', 'context_access', 1, now())",
                (world["a"],),
            )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, world["a"], patient_id="p1"):
            app.execute(
                "INSERT INTO health_consent (tenant_id, patient_id, purpose, "
                "policy_version) VALUES (%s, 'p2', 'context_access', 1)",
                (world["a"],),
            )


def test_app_role_cannot_write_policies(app, world):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, world["a"]):
            app.execute(
                "INSERT INTO health_consent_policy "
                "(tenant_id, purpose, version, text_sha256, effective_at) "
                "VALUES (%s, 'context_access', 7, %s, now())",
                (world["a"], "0" * 64),
            )


# --- audit ---------------------------------------------------------------


def test_grant_revoke_and_checks_are_audited_including_denials(app, world):
    with pytest.raises(ConsentRequired):
        _require(app, world)
    consent_id = _grant(app, world)
    _require(app, world)
    revoke_consent(
        app, tenant_id=world["a"], patient_id="p1", consent_id=consent_id
    )
    with pytest.raises(ConsentRequired):
        _require(app, world)
    assert _events(world) == [
        ("consent_check", CONTEXT_ACCESS, "deny", None),
        ("consent_granted", CONTEXT_ACCESS, "ok", 1),
        ("consent_check", CONTEXT_ACCESS, "allow", 1),
        ("consent_revoked", CONTEXT_ACCESS, "ok", 1),
        ("consent_check", CONTEXT_ACCESS, "deny", None),
    ]


def test_audit_table_has_no_free_text_columns(world):
    with psycopg.connect(world["url"]) as admin:
        columns = {
            row[0]
            for row in admin.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'health_audit_event'"
            )
        }
    assert columns == {
        "event_id",
        "tenant_id",
        "patient_id",
        "event_type",
        "purpose",
        "policy_version",
        "outcome",
        "occurred_at",
        # Added by migration 003: enumerated codes only (CHECK constraints).
        "provider",
        "content_class",
        "reason_code",
        # Added by migration 004: a number 0-4, never text.
        "safety_level",
    }


def test_audit_is_append_only_for_the_app_role(app, world):
    _grant(app, world)
    for statement in (
        "UPDATE health_audit_event SET outcome = 'deny'",
        "DELETE FROM health_audit_event",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with scoped_transaction(app, world["a"]):
                app.execute(statement)


def test_audit_rows_are_isolated_by_tenant(app, world):
    _grant(app, world, tenant="a")
    _grant(app, world, tenant="b")
    with scoped_transaction(app, world["a"]):
        tenants = {
            row[0]
            for row in app.execute("SELECT tenant_id FROM health_audit_event")
        }
    assert tenants == {world["a"]}


# --- each protection layer is checked on its own -------------------------
# Row level security and SQL grants overlap. These tests fail if either
# layer alone is weakened, instead of being hidden by the other.


def test_revoke_and_rewrite_in_one_statement_is_denied(app, world):
    _grant(app, world)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, world["a"], patient_id="p1"):
            app.execute(
                "UPDATE health_consent "
                "SET revoked_at = now(), policy_version = 9"
            )


def test_active_consent_cannot_be_updated_without_being_revoked(app, world):
    _grant(app, world)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with scoped_transaction(app, world["a"], patient_id="p1"):
            app.execute("UPDATE health_consent SET revoked_at = NULL")


EXPECTED_TABLE_PRIVILEGES = {
    ("health_patient", "SELECT"),
    ("health_patient", "INSERT"),
    ("health_patient", "UPDATE"),
    ("health_patient", "DELETE"),
    ("health_consent_policy", "SELECT"),
    ("health_consent", "SELECT"),
    ("health_consent", "INSERT"),
    # No table-level UPDATE on health_consent: only the revoked_at column
    # (see test_only_revoked_at_is_updatable_on_consents).
    ("health_audit_event", "SELECT"),
    ("health_audit_event", "INSERT"),
}


def test_app_role_table_grants_are_exactly_the_expected_ones(world):
    with psycopg.connect(world["url"]) as admin:
        grants = {
            (table, privilege)
            for table, privilege in admin.execute(
                "SELECT c.relname, p.privilege "
                "FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "CROSS JOIN (VALUES ('SELECT'),('INSERT'),('UPDATE'),"
                "('DELETE'),('TRUNCATE'),('REFERENCES'),('TRIGGER')) "
                "AS p(privilege) "
                "WHERE n.nspname = 'public' AND c.relkind = 'r' "
                "AND c.relname LIKE 'health\\_%' "
                "AND has_table_privilege('rkjo_health_app', c.oid, "
                "p.privilege)"
            )
        }
    assert grants == EXPECTED_TABLE_PRIVILEGES


def test_only_revoked_at_is_updatable_on_consents(world):
    with psycopg.connect(world["url"]) as admin:
        updatable = {
            column
            for (column,) in admin.execute(
                "SELECT a.attname FROM pg_attribute a "
                "WHERE a.attrelid = 'health_consent'::regclass "
                "AND a.attnum > 0 AND NOT a.attisdropped "
                "AND has_column_privilege('rkjo_health_app', "
                "'health_consent', a.attname, 'UPDATE')"
            )
        }
    # has_column_privilege is also true via a table-level UPDATE grant.
    assert updatable == {"revoked_at"}
