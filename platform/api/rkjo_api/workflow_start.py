"""Atomically start a workflow and enqueue its first dispatch intent.

Shared by the legacy ``POST /workflows/executions/{id}/start`` route and the
public ``POST /v1/workflows/runs`` route so both follow the same transaction,
authorization and outbox rules.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import psycopg
from fastapi import HTTPException

from rkjo_api.identity import AuthenticatedIdentity
from rkjo_api.workflow_security import authorize_workflow_start, bind_workflow_metadata
from rkjo_kernel.workflow.async_dispatch import AsyncWorkflowDispatcher
from rkjo_kernel.workflow.agent_routing import WorkflowAgentRouter
from rkjo_kernel.workflow.engine import WorkflowEngine
from rkjo_kernel.workflow.exceptions import InvalidWorkflowTransitionError, WorkflowDomainError
from rkjo_kernel.workflow.models.workflow_definition import WorkflowDefinition
from rkjo_kernel.workflow.models.workflow_execution import WorkflowExecution
from rkjo_kernel.workflow.outbox import OutboxMessage


@dataclass(frozen=True, slots=True)
class StartedWorkflow:
    execution: WorkflowExecution
    step_id: str
    queue_name: str
    message_id: str
    correlation_id: str


def _start_in_uow(uow, engine: WorkflowEngine, execution: WorkflowExecution, identity, dispatcher, router) -> StartedWorkflow:
    authorize_workflow_start(identity, execution)
    engine.start(execution)
    step = engine.start_next_step(execution)
    if step is None:
        raise ValueError("Workflow has no executable step.")
    route = router.resolve(step)
    queue_name, message = dispatcher.prepare(
        step=step,
        context=execution.context,
        queue_name=route.queue_name,
        execution_id=execution.execution_id,
        reply_queue=os.getenv("RKJO_WORKFLOW_RESULT_QUEUE", "rkjo.workflow.results"),
        target_agent_name=route.agent_name,
    )
    uow.outbox.add(OutboxMessage(outbox_id=message.message_id, queue_name=queue_name, message=message,
                                 created_at=datetime.now(timezone.utc)))
    uow.commit()
    return StartedWorkflow(execution=execution, step_id=step.step_id, queue_name=queue_name,
                           message_id=message.message_id, correlation_id=message.correlation_id)


def _guard(action: Callable[[], StartedWorkflow]) -> StartedWorkflow:
    try:
        return action()
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="No available workflow agent.") from exc
    except psycopg.Error as exc:
        raise HTTPException(status_code=503, detail="Workflow transaction unavailable.") from exc
    except HTTPException:
        raise
    except (ValueError, InvalidWorkflowTransitionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def start_existing_execution(*, execution_id: str, identity: AuthenticatedIdentity,
                             dispatcher: AsyncWorkflowDispatcher, router: WorkflowAgentRouter,
                             uow_factory, metrics=None) -> StartedWorkflow:
    def action() -> StartedWorkflow:
        with uow_factory() as uow:
            engine = WorkflowEngine(repository=uow.workflows, metrics=metrics)
            try:
                execution = engine.load_execution(execution_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail="Workflow execution not found.") from exc
            return _start_in_uow(uow, engine, execution, identity, dispatcher, router)

    return _guard(action)


def create_and_start_execution(*, definition: WorkflowDefinition, input_data: dict[str, Any],
                               metadata: dict[str, Any], identity: AuthenticatedIdentity,
                               dispatcher: AsyncWorkflowDispatcher, router: WorkflowAgentRouter,
                               uow_factory, metrics=None) -> StartedWorkflow:
    """Create and start in one transaction: no orphan pending runs on failure."""
    bound = bind_workflow_metadata(identity, metadata)

    def action() -> StartedWorkflow:
        with uow_factory() as uow:
            engine = WorkflowEngine(repository=uow.workflows, metrics=metrics)
            try:
                execution = engine.create_execution(definition, input_data=input_data, metadata=bound)
            except (WorkflowDomainError, ValueError, KeyError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return _start_in_uow(uow, engine, execution, identity, dispatcher, router)

    return _guard(action)
