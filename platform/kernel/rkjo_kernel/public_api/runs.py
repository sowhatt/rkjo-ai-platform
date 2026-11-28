"""Public, client-facing view of a workflow execution."""

from __future__ import annotations

from typing import Any


def run_view(payload: dict[str, Any], *, updated_at: str | None = None) -> dict[str, Any]:
    """Build ``{id, workflow, status, ...}`` from a serialized execution.

    ``payload`` is the dict produced by the workflow repository serializer, so
    this works both on loaded executions and on raw ``workflow_executions`` rows.
    Internal authority metadata (tenant, subject, trace ids) is never exposed.
    """
    definition = payload.get("definition") or {}
    steps = sorted(definition.get("steps") or [], key=lambda s: s.get("position", 0))
    status = payload.get("status")
    output = None
    if status == "completed" and steps:
        outputs = (payload.get("context") or {}).get("outputs") or {}
        last = steps[-1]
        output = outputs.get(last.get("step_id"), last.get("output"))
    view = {
        "id": payload.get("execution_id"),
        "workflow": definition.get("workflow_id"),
        "status": status,
        "created_at": payload.get("created_at"),
        "updated_at": updated_at or payload.get("completed_at") or payload.get("started_at") or payload.get("created_at"),
        "steps": [{"name": s.get("name"), "status": s.get("status")} for s in steps],
        "error": payload.get("error"),
        "output": output,
    }
    return view


class PostgresRunCatalog:
    """List a tenant's workflow executions, newest first, with keyset paging."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def list(self, tenant_id: str, *, limit: int, cursor: str | None,
             workflow: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
        import psycopg
        from psycopg.rows import dict_row

        from rkjo_kernel.public_api.documents import decode_cursor, encode_cursor

        after = decode_cursor(cursor) if cursor else None
        with psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5) as conn:
            if conn.execute("SELECT to_regclass('workflow_executions') AS t").fetchone()["t"] is None:
                return [], None
            rows = conn.execute(
                """
                SELECT execution_id, payload, created_at, updated_at FROM workflow_executions
                WHERE payload->'metadata'->>'tenant_id' = %(tenant)s
                  AND (%(workflow)s::text IS NULL OR workflow_id = %(workflow)s::text)
                  AND (%(after_ts)s::timestamptz IS NULL
                       OR (created_at, execution_id) < (%(after_ts)s::timestamptz, %(after_id)s::text))
                ORDER BY created_at DESC, execution_id DESC
                LIMIT %(limit)s
                """,
                {"tenant": tenant_id, "workflow": workflow, "after_ts": after[0] if after else None,
                 "after_id": after[1] if after else None, "limit": limit + 1},
            ).fetchall()
        page = rows[:limit]
        items = [run_view(r["payload"], updated_at=r["updated_at"].isoformat()) for r in page]
        next_cursor = (encode_cursor(page[-1]["created_at"], page[-1]["execution_id"])
                       if len(rows) > limit else None)
        return items, next_cursor
