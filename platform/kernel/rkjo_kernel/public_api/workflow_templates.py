"""Named, tenant-scoped workflow templates.

Public clients run workflows by name (``run_workflow("onboarding", input)``)
instead of shipping full step definitions. Administrators publish templates;
the definition is validated with the kernel models before it is stored.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Protocol

import psycopg
from psycopg.rows import dict_row

from rkjo_kernel.workflow.exceptions import WorkflowDomainError
from rkjo_kernel.workflow.models.workflow_definition import WorkflowDefinition
from rkjo_kernel.workflow.models.workflow_step import WorkflowStep

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
STEP_FIELDS = {"step_id", "name", "agent_name", "capability_name", "description", "position", "input_mapping", "metadata"}
RESERVED_STEP_METADATA = {"tenant_id", "user_id", "subject", "role", "api_role", "policy_context", "permissions"}


@dataclass(frozen=True, slots=True)
class WorkflowTemplate:
    tenant_id: str
    name: str
    description: str | None
    version: str
    steps: tuple[dict[str, Any], ...]
    updated_at: datetime

    def to_definition(self) -> WorkflowDefinition:
        return WorkflowDefinition(
            workflow_id=self.name,
            name=self.name,
            version=self.version,
            description=self.description,
            steps=[WorkflowStep(**{k: v for k, v in s.items() if k in STEP_FIELDS}) for s in self.steps],
        )


def validate_template(*, tenant_id: str, name: str, description: str | None, version: str,
                      steps: list[dict[str, Any]]) -> WorkflowTemplate:
    if not _NAME_RE.match(name or ""):
        raise ValueError("Workflow name must match [a-z0-9][a-z0-9_-]{0,62}.")
    if not steps:
        raise ValueError("A workflow template needs at least one step.")
    cleaned = []
    for step in steps:
        unknown = set(step) - STEP_FIELDS
        if unknown:
            raise ValueError(f"Unknown step fields: {', '.join(sorted(unknown))}.")
        if RESERVED_STEP_METADATA.intersection(step.get("metadata") or {}):
            raise ValueError("Step authority metadata is server-managed.")
        cleaned.append(dict(step))
    template = WorkflowTemplate(tenant_id=tenant_id, name=name, description=description, version=version or "1.0.0",
                                steps=tuple(cleaned), updated_at=datetime.now(timezone.utc))
    try:
        template.to_definition()
    except (WorkflowDomainError, TypeError) as exc:
        raise ValueError(str(exc)) from exc
    return template


class WorkflowTemplateStore(Protocol):
    def put(self, template: WorkflowTemplate) -> WorkflowTemplate: ...
    def get(self, tenant_id: str, name: str) -> WorkflowTemplate | None: ...
    def list(self, tenant_id: str) -> list[WorkflowTemplate]: ...
    def delete(self, tenant_id: str, name: str) -> bool: ...


class InMemoryWorkflowTemplateStore:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], WorkflowTemplate] = {}
        self._lock = threading.Lock()

    def put(self, template: WorkflowTemplate) -> WorkflowTemplate:
        with self._lock:
            template = replace(template, updated_at=datetime.now(timezone.utc))
            self._items[(template.tenant_id, template.name)] = template
            return template

    def get(self, tenant_id: str, name: str) -> WorkflowTemplate | None:
        return self._items.get((tenant_id, name))

    def list(self, tenant_id: str) -> list[WorkflowTemplate]:
        return sorted((t for (tid, _), t in self._items.items() if tid == tenant_id), key=lambda t: t.name)

    def delete(self, tenant_id: str, name: str) -> bool:
        with self._lock:
            return self._items.pop((tenant_id, name), None) is not None


SCHEMA = """
CREATE TABLE IF NOT EXISTS rkjo_workflow_templates (
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    version TEXT NOT NULL,
    steps JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, name)
);
"""


class PostgresWorkflowTemplateStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def _connect(self):
        return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5)

    def initialize_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(SCHEMA)

    @staticmethod
    def _row(row) -> WorkflowTemplate:
        return WorkflowTemplate(tenant_id=row["tenant_id"], name=row["name"], description=row["description"],
                                version=row["version"], steps=tuple(row["steps"]), updated_at=row["updated_at"])

    def put(self, template: WorkflowTemplate) -> WorkflowTemplate:
        with self._connect() as conn:
            row = conn.execute(
                "INSERT INTO rkjo_workflow_templates (tenant_id, name, description, version, steps) "
                "VALUES (%s, %s, %s, %s, %s::jsonb) ON CONFLICT (tenant_id, name) DO UPDATE SET "
                "description = EXCLUDED.description, version = EXCLUDED.version, steps = EXCLUDED.steps, "
                "updated_at = NOW() RETURNING *",
                (template.tenant_id, template.name, template.description, template.version,
                 json.dumps(list(template.steps))),
            ).fetchone()
        return self._row(row)

    def get(self, tenant_id: str, name: str) -> WorkflowTemplate | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM rkjo_workflow_templates WHERE tenant_id = %s AND name = %s",
                               (tenant_id, name)).fetchone()
        return self._row(row) if row else None

    def list(self, tenant_id: str) -> list[WorkflowTemplate]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM rkjo_workflow_templates WHERE tenant_id = %s ORDER BY name",
                                (tenant_id,)).fetchall()
        return [self._row(r) for r in rows]

    def delete(self, tenant_id: str, name: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM rkjo_workflow_templates WHERE tenant_id = %s AND name = %s",
                                (tenant_id, name)).rowcount == 1
