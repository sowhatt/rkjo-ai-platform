"""Tenant and patient scoping for the health schema (row level security).

Rules enforced here and in migrations/001_health_rls.sql:
  * The application acts as ``rkjo_health_app``: not superuser, no BYPASSRLS.
    Superusers and BYPASSRLS roles ignore RLS entirely.
  * Context is set with transaction-local settings, so it cannot leak to the
    next user of a pooled connection.
  * No context, or an empty tenant, matches no row (deny by default).

Known limit: settings are plain GUCs, so any code running as the application
role could change them. Only this module may set them; code review must
reject any other ``set_config('rkjo.*')`` call.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

APP_ROLE = "rkjo_health_app"
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def apply_migrations(connection: psycopg.Connection) -> list[str]:
    """Apply every migration file in order (idempotent). Use an owner role."""
    applied = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        connection.execute(path.read_text(encoding="utf-8"))
        applied.append(path.name)
    return applied


@contextmanager
def scoped_transaction(
    connection: psycopg.Connection,
    tenant_id: str,
    patient_id: str | None = None,
):
    """Run a transaction as the app role, scoped to a tenant (and patient)."""
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id is required.")
    if patient_id is not None and (
        not isinstance(patient_id, str) or not patient_id.strip()
    ):
        raise ValueError("patient_id must be a non-empty string or None.")
    if connection.info.transaction_status != TransactionStatus.IDLE:
        # A savepoint would let SET LOCAL leak into the outer transaction.
        raise RuntimeError(
            "scoped_transaction needs a connection outside a transaction."
        )

    with connection.transaction():
        connection.execute(
            sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(APP_ROLE))
        )
        connection.execute(
            "SELECT set_config('rkjo.tenant_id', %s, true)", (tenant_id,)
        )
        connection.execute(
            "SELECT set_config('rkjo.patient_id', %s, true)",
            (patient_id or "",),
        )
        yield connection
