"""Audit events of the answering pipeline (codes only, never text).

Sensitive by nature: a safety alert linked to a patient reveals a risk
category. Access is limited by row level security (tenant, patient) and the
table is append-only. Retention rules are not defined yet.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rkjo_health.rls import scoped_transaction

EVENT_TYPES = frozenset({
    "consent_granted", "consent_revoked", "consent_check",
    "egress_check", "safety_alert", "pipeline_outcome",
})
OUTCOMES = frozenset({"ok", "allow", "deny"})
_CODE = re.compile(r"^[a-z_]{1,40}$")


@dataclass(frozen=True)
class AuditEvent:
    tenant_id: str
    patient_id: str | None
    event_type: str
    outcome: str
    reason_code: str
    safety_level: int | None = None

    def __post_init__(self):
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
            raise ValueError("tenant_id is required.")
        if self.patient_id is not None and (
            not isinstance(self.patient_id, str) or not self.patient_id.strip()
        ):
            raise ValueError("patient_id must be a non-empty string or None.")
        if self.event_type not in EVENT_TYPES:
            raise ValueError("unknown event_type.")
        if self.outcome not in OUTCOMES:
            raise ValueError("unknown outcome.")
        if not isinstance(self.reason_code, str) or not _CODE.fullmatch(self.reason_code):
            raise ValueError("reason_code must be a short lowercase code.")
        level = self.safety_level
        if level is not None and (
            type(level) is not int or not 0 <= level <= 4
        ):
            raise ValueError("safety_level must be an integer from 0 to 4.")


def record_event(connection, event: AuditEvent) -> None:
    with scoped_transaction(connection, event.tenant_id, event.patient_id):
        connection.execute(
            "INSERT INTO health_audit_event (tenant_id, patient_id, event_type, "
            "outcome, reason_code, safety_level) VALUES (%s, %s, %s, %s, %s, %s)",
            (event.tenant_id, event.patient_id, event.event_type, event.outcome,
             event.reason_code, event.safety_level),
        )


def make_db_audit(connect):
    """An audit hook writing each event with a fresh connection."""

    def audit(event: AuditEvent) -> None:
        with connect() as connection:
            record_event(connection, event)

    return audit
