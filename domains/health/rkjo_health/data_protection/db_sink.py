"""Persistent audit sink for the egress guard (codes only, never text)."""

from __future__ import annotations

from rkjo_health.data_protection.egress import EgressEvent
from rkjo_health.rls import scoped_transaction


def record_egress_event(connection, event: EgressEvent) -> None:
    with scoped_transaction(connection, event.tenant_id, event.patient_id):
        connection.execute(
            "INSERT INTO health_audit_event (tenant_id, patient_id, event_type, "
            "outcome, provider, content_class, reason_code) "
            "VALUES (%s, %s, 'egress_check', %s, %s, %s, %s)",
            (event.tenant_id, event.patient_id, event.outcome,
             event.provider, event.content_class, event.reason_code),
        )
