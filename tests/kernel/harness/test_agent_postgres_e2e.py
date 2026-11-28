"""Agent run + human approval survive process restarts on real PostgreSQL."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from rkjo_kernel.harness import AgentCatalog, AgentRunner, AgentSpec, PostgresHarnessStateStore, tool
from rkjo_kernel.mission.execution_context import ExecutionContext
from rkjo_kernel.tools.approval import ToolApprovalService
from rkjo_kernel.tools.approval_postgres import PostgresToolApprovalStore

from tests.kernel.harness._scripted_llm import ScriptedLLM, call

psycopg = pytest.importorskip("psycopg")
DATABASE_URL = os.getenv("RKJO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="RKJO_TEST_DATABASE_URL is required for real PostgreSQL E2E")


def connect():
    return psycopg.connect(DATABASE_URL)


executed = []


@tool(requires_approval=True)
def transfer(amount: int) -> str:
    """Transfer money."""
    executed.append(amount)
    return f"transferred {amount}"


AGENT = AgentSpec(name="banker", instructions="x", tools=(transfer,))


def new_runner(llm):
    return AgentRunner(
        llm=llm,
        store=PostgresHarnessStateStore(connect, ensure_schema=True),
        catalog=AgentCatalog([AGENT]),
        approval_service=ToolApprovalService(PostgresToolApprovalStore(connect, ensure_schema=True)),
    )


def test_suspended_run_resumes_in_a_new_process_after_approval():
    tenant = f"tenant-{uuid4()}"
    first = new_runner(ScriptedLLM([[call("transfer", "c1", amount=10)]]))
    run = first.run("banker", "Vire 10", context=ExecutionContext(mission_id=f"m-{uuid4()}", tenant_id=tenant))
    assert run.status == "suspended" and executed == []

    # "new process": fresh stores, fresh runner, fresh LLM
    second = new_runner(ScriptedLLM(["Virement effectué."]))
    assert second.get(run.run_id, tenant_id="other-tenant") is None
    done = second.decide_approval(
        run.run_id, run.pending_approvals[0]["approval_id"], approved=True, decided_by="ops", tenant_id=tenant,
    )
    assert done.status == "completed" and done.output == "Virement effectué."
    assert executed == [10]
    assert second.get(run.run_id, tenant_id=tenant).tool_calls[0]["output_preview"] == "transferred 10"
