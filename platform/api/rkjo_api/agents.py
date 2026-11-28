"""HTTP API for durable agent runs (tool-calling harness)."""

from __future__ import annotations

from typing import Any, Iterator, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from rkjo_api.identity import AuthenticatedIdentity
from rkjo_api.workflow_security import require_workflow_identity
from rkjo_kernel.harness.runner import AgentRunner
from rkjo_kernel.llm.models import LLMMessage
from rkjo_kernel.mission.execution_context import ExecutionContext

router = APIRouter(prefix="/agents", tags=["agents"])


def get_agent_runner() -> Iterator[AgentRunner]:
    from rkjo_kernel.harness.factory import open_agent_runner

    try:
        manager = open_agent_runner()
        runner = manager.__enter__()
    except (RuntimeError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Agent runtime unavailable.") from exc
    try:
        yield runner
    finally:
        manager.__exit__(None, None, None)


class AgentMessageIn(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=100_000)


class AgentRunRequest(BaseModel):
    agent: str = Field(min_length=1, max_length=100)
    input: str | None = Field(default=None, min_length=1, max_length=100_000)
    messages: list[AgentMessageIn] | None = Field(default=None, max_length=200)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecisionRequest(BaseModel):
    approved: bool
    reason: str | None = Field(default=None, max_length=2000)


def _public(result) -> dict[str, Any]:
    return result.to_dict()


@router.get("")
def list_agents(
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    runner: AgentRunner = Depends(get_agent_runner),
) -> dict[str, Any]:
    return {
        "agents": [
            {
                "name": spec.name,
                "description": spec.description,
                "tools": [t.name for t in spec.tools] + [f"delegate_to_{s.name}" for s in spec.subagents],
                "max_steps": spec.max_steps,
            }
            for spec in runner.catalog.list()
        ]
    }


@router.post("/runs")
def create_run(
    body: AgentRunRequest,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    runner: AgentRunner = Depends(get_agent_runner),
) -> dict[str, Any]:
    if (body.input is None) == (body.messages is None):
        raise HTTPException(status_code=422, detail="Provide exactly one of 'input' or 'messages'.")
    if body.agent not in runner.catalog:
        raise HTTPException(status_code=404, detail="Unknown agent.")
    payload: Any = body.input
    if body.messages is not None:
        payload = [LLMMessage(role=m.role, content=m.content) for m in body.messages]
        if not payload or payload[-1].role != "user":
            raise HTTPException(status_code=422, detail="The last message must come from the user.")
    context = ExecutionContext(
        mission_id=f"agent-{uuid4()}",
        tenant_id=identity.tenant_id,
        user_id=identity.subject,
        request_id=str(uuid4()),
    )
    metadata = {k: v for k, v in body.metadata.items() if isinstance(v, (str, int, float, bool))}
    return _public(runner.run(body.agent, payload, context=context, metadata={**metadata, "requested_by": identity.subject}))


@router.get("/runs/{run_id}")
def get_run(
    run_id: str,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    runner: AgentRunner = Depends(get_agent_runner),
) -> dict[str, Any]:
    result = runner.get(run_id, tenant_id=identity.tenant_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Agent run not found.")
    return _public(result)


@router.post("/runs/{run_id}/resume")
def resume_run(
    run_id: str,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    runner: AgentRunner = Depends(get_agent_runner),
) -> dict[str, Any]:
    try:
        return _public(runner.resume(run_id, tenant_id=identity.tenant_id, user_id=identity.subject))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Agent run not found.") from exc


@router.post("/runs/{run_id}/approvals/{approval_id}")
def decide_approval(
    run_id: str,
    approval_id: str,
    body: ApprovalDecisionRequest,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    runner: AgentRunner = Depends(get_agent_runner),
) -> dict[str, Any]:
    try:
        return _public(runner.decide_approval(
            run_id, approval_id, approved=body.approved, decided_by=identity.subject,
            tenant_id=identity.tenant_id, reason=body.reason,
        ))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Approval not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/runs/{run_id}/cancel")
def cancel_run(
    run_id: str,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    runner: AgentRunner = Depends(get_agent_runner),
) -> dict[str, Any]:
    try:
        return _public(runner.cancel(run_id, tenant_id=identity.tenant_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Agent run not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
