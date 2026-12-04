"""Consent engine v0: purposes, policy versions, revocation, audit.

Rules:
  * Deny by default. Any exception raised here means "no access".
  * No cache: every check reads the database.
  * A consent is valid only for the current, effective policy version of its
    purpose. A new policy version means the patient must consent again.
  * Revocation sets ``revoked_at``; rows are never deleted or reactivated
    (enforced by row level security and column grants, see migration 002).
  * Denials are audited too: the audit row is written and committed before
    ``ConsentRequired`` is raised.
  * Audit rows hold identifiers, purpose, version and outcome only.

Not implemented yet: HTTP endpoints (they need the patient identity mapping),
withdrawal of dependent data, and erasure.
"""

from __future__ import annotations

import uuid

import psycopg

from rkjo_health.rls import scoped_transaction
from psycopg.pq import TransactionStatus

CONTEXT_ACCESS = "context_access"
PERSONALIZATION = "personalization"
PURPOSES = frozenset({CONTEXT_ACCESS, PERSONALIZATION})


class ConsentError(ValueError):
    """The grant request is invalid (stale, unknown or future policy)."""


class ConsentRequired(PermissionError):
    """No valid consent: the caller must refuse access (HTTP 403)."""


class ConsentNotFound(LookupError):
    """No active consent with that id for this patient."""


class ConsentUnavailable(RuntimeError):
    """The consent store failed. Treat as a denial."""


_CURRENT_VERSION = (
    "SELECT max(version) FROM health_consent_policy "
    "WHERE tenant_id = rkjo_health_current_tenant() "
    "AND purpose = %s AND effective_at <= now()"
)

_ACTIVE_VERSION = (
    "SELECT c.policy_version FROM health_consent c "
    "WHERE c.purpose = %s AND c.revoked_at IS NULL "
    "AND c.tenant_id = rkjo_health_current_tenant() "
    "AND c.patient_id = rkjo_health_current_patient() "
    "AND c.policy_version = ("
    "  SELECT max(p.version) FROM health_consent_policy p "
    "  WHERE p.tenant_id = c.tenant_id AND p.purpose = c.purpose "
    "  AND p.effective_at <= now())"
)


def _purpose(purpose: str) -> str:
    if purpose not in PURPOSES:
        raise ValueError(f"Unknown consent purpose: {purpose!r}")
    return purpose


def _patient(patient_id) -> str:
    if not isinstance(patient_id, str) or not patient_id.strip():
        raise ValueError("patient_id is required.")
    return patient_id


def _audit(connection, tenant_id, patient_id, event_type, purpose, version, outcome):
    connection.execute(
        "INSERT INTO health_audit_event "
        "(tenant_id, patient_id, event_type, purpose, policy_version, outcome) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (tenant_id, patient_id, event_type, purpose, version, outcome),
    )


def _active_version(connection, purpose: str):
    row = connection.execute(_ACTIVE_VERSION, (purpose,)).fetchone()
    return row[0] if row else None


def grant_consent(
    connection,
    *,
    tenant_id: str,
    patient_id: str,
    purpose: str,
    policy_version: int,
) -> uuid.UUID:
    """Record consent for the current policy version. Idempotent."""
    _purpose(purpose)
    _patient(patient_id)
    try:
        with scoped_transaction(connection, tenant_id, patient_id):
            current = connection.execute(
                _CURRENT_VERSION, (purpose,)
            ).fetchone()[0]
            if current is None or current != policy_version:
                raise ConsentError("Policy version is not the current one.")

            existing = connection.execute(
                "SELECT consent_id, policy_version FROM health_consent "
                "WHERE purpose = %s AND revoked_at IS NULL FOR UPDATE",
                (purpose,),
            ).fetchone()
            if existing:
                if existing[1] == policy_version:
                    return existing[0]
                # Older version: close it, then record the renewal.
                connection.execute(
                    "UPDATE health_consent SET revoked_at = now() "
                    "WHERE consent_id = %s",
                    (existing[0],),
                )
                _audit(connection, tenant_id, patient_id, "consent_revoked",
                       purpose, existing[1], "ok")

            consent_id = connection.execute(
                "INSERT INTO health_consent "
                "(tenant_id, patient_id, purpose, policy_version) "
                "VALUES (%s, %s, %s, %s) RETURNING consent_id",
                (tenant_id, patient_id, purpose, policy_version),
            ).fetchone()[0]
            _audit(connection, tenant_id, patient_id, "consent_granted",
                   purpose, policy_version, "ok")
            return consent_id
    except psycopg.errors.UniqueViolation:
        raise ConsentUnavailable("Concurrent grant, retry.") from None


def revoke_consent(
    connection, *, tenant_id: str, patient_id: str, consent_id
) -> None:
    """Revoke an active consent of this patient. History is kept."""
    _patient(patient_id)
    consent_id = uuid.UUID(str(consent_id))
    with scoped_transaction(connection, tenant_id, patient_id):
        row = connection.execute(
            "UPDATE health_consent SET revoked_at = now() "
            "WHERE consent_id = %s AND revoked_at IS NULL "
            "RETURNING purpose, policy_version",
            (consent_id,),
        ).fetchone()
        if row is None:
            raise ConsentNotFound("No active consent with that id.")
        _audit(connection, tenant_id, patient_id, "consent_revoked",
               row[0], row[1], "ok")


def require_consent(
    connection, *, tenant_id: str, patient_id: str, purpose: str
) -> None:
    """Raise ConsentRequired unless a valid consent exists. Always audited."""
    _purpose(purpose)
    if not isinstance(patient_id, str) or not patient_id.strip():
        raise ConsentRequired("Patient required.")
    try:
        with scoped_transaction(connection, tenant_id, patient_id):
            version = _active_version(connection, purpose)
            _audit(connection, tenant_id, patient_id, "consent_check",
                   purpose, version, "allow" if version is not None else "deny")
    except psycopg.Error:
        raise ConsentUnavailable("Consent store unavailable.") from None
    if version is None:
        raise ConsentRequired("Valid consent required.")


def has_consent_in_scope(connection, purpose: str) -> bool:
    """Read-only check inside an open ``scoped_transaction`` (no audit).

    Use it to keep consent and data access in one transaction, so a
    revocation cannot slip in between. A tenant-only scope (no patient)
    never counts as consent.
    """
    _purpose(purpose)
    if connection.info.transaction_status == TransactionStatus.IDLE:
        raise RuntimeError("has_consent_in_scope needs an open scoped_transaction.")
    return _active_version(connection, purpose) is not None
