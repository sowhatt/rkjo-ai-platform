"""PostgreSQL store for durable human approvals of tool calls."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable

from rkjo_kernel.tools.approval import ApprovalStatus, ToolApproval


class PostgresToolApprovalStore:
    TABLE = "rkjo_tool_approvals"

    def __init__(self, connection_factory: Callable[[], Any], *, ensure_schema: bool = False) -> None:
        self._connection_factory = connection_factory
        if ensure_schema:
            self.ensure_schema()

    def ensure_schema(self) -> None:
        self._execute(
            f"""CREATE TABLE IF NOT EXISTS {self.TABLE} (
                approval_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                mission_id TEXT NULL,
                trace_id TEXT NULL,
                status TEXT NOT NULL,
                requested_by TEXT NULL,
                decided_by TEXT NULL,
                reason TEXT NULL,
                metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL,
                decided_at TIMESTAMPTZ NULL
            )""",
            (),
            fetch=False,
        )

    def save(self, approval: ToolApproval) -> ToolApproval:
        row = self._execute(
            f"""INSERT INTO {self.TABLE} (approval_id, tenant_id, tool_name, mission_id, trace_id, status,
                requested_by, decided_by, reason, metadata, created_at, decided_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)
            ON CONFLICT (approval_id) DO UPDATE SET
                status=EXCLUDED.status, decided_by=EXCLUDED.decided_by,
                reason=EXCLUDED.reason, decided_at=EXCLUDED.decided_at
            WHERE {self.TABLE}.tenant_id=EXCLUDED.tenant_id
            RETURNING approval_id""",
            (
                approval.approval_id, approval.tenant_id, approval.tool_name, approval.mission_id,
                approval.trace_id, approval.status.value, approval.requested_by, approval.decided_by,
                approval.reason, json.dumps(approval.metadata, default=str), approval.created_at,
                approval.decided_at,
            ),
        )
        if row is None:
            raise ValueError("Cannot overwrite approval across tenant boundary")
        return approval

    def get(self, approval_id: str, *, tenant_id: str) -> ToolApproval | None:
        rows = self._execute(
            f"""SELECT approval_id, tenant_id, tool_name, mission_id, trace_id, status, requested_by,
                decided_by, reason, metadata, created_at, decided_at
            FROM {self.TABLE} WHERE approval_id=%s AND tenant_id=%s""",
            (approval_id, tenant_id),
            fetch="all",
        )
        if not rows:
            return None
        r = rows[0]
        metadata = json.loads(r[9]) if isinstance(r[9], str) else dict(r[9] or {})
        return ToolApproval(
            approval_id=str(r[0]), tenant_id=str(r[1]), tool_name=str(r[2]), mission_id=r[3], trace_id=r[4],
            status=ApprovalStatus(r[5]), requested_by=r[6], decided_by=r[7], reason=r[8], metadata=metadata,
            created_at=_aware(r[10]), decided_at=_aware(r[11]) if r[11] is not None else None,
        )

    def _execute(self, sql: str, params: tuple[Any, ...], *, fetch: Any = "one") -> Any:
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            result = None
            if fetch == "one":
                result = cursor.fetchone()
            elif fetch == "all":
                result = list(cursor.fetchall())
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
            connection.close()


def _aware(value: Any) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
