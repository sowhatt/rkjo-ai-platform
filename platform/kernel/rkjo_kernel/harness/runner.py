"""Public entrypoint for running agents: ``AgentRunner``.

API routes, workers, domains and the public ``/v1/ask`` endpoint should only
use this module::

    runner = AgentRunner(llm=gateway, store=PostgresHarnessStateStore(...))
    result = runner.run("assistant", "Quelle heure est-il ?", context=ctx)
    if result.status == "suspended":
        runner.decide_approval(result.run_id, approval_id, approved=True,
                               decided_by="alice", tenant_id=ctx.tenant_id)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable
from uuid import uuid4

from rkjo_kernel.harness.agent_loop import (
    AgentLoopExecutor,
    AgentSpec,
    LLMGenerate,
    SubAgentOutcome,
    new_run_data,
)
from rkjo_kernel.harness.checkpoint import CheckpointService
from rkjo_kernel.harness.compaction import ContextCompactor, LLMSummarizer, Summarizer
from rkjo_kernel.harness.function_tools import FunctionTool
from rkjo_kernel.harness.port import HarnessStatePort
from rkjo_kernel.harness.runtime import AgentHarness, HarnessPolicy
from rkjo_kernel.harness.state import HarnessState, HarnessStateStatus
from rkjo_kernel.llm.models import LLMMessage
from rkjo_kernel.mission.execution_context import ExecutionContext
from rkjo_kernel.runtime.retry_policy import RetryPolicy
from rkjo_kernel.tools.approval import ApprovalStatus, ToolApprovalService
from rkjo_kernel.tools.context import ToolExecutionContext

DEPTH_KEY = "agent_depth"


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """Price in an arbitrary currency per million tokens."""

    input_per_million: float
    output_per_million: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_million + output_tokens * self.output_per_million) / 1_000_000


def estimate_cost(usage: dict[str, Any], pricing: dict[str, ModelPricing] | None) -> float | None:
    """Cost from per-model usage; ``None`` when a used model has no price."""
    if not pricing:
        return None
    total = 0.0
    for model, numbers in (usage.get("by_model") or {}).items():
        price = pricing.get(model)
        if price is None:
            return None
        total += price.cost(int(numbers.get("input_tokens", 0)), int(numbers.get("output_tokens", 0)))
    return round(total, 8)


@dataclass(frozen=True)
class AgentRunResult:
    run_id: str
    agent: str
    status: str
    tenant_id: str
    mission_id: str
    trace_id: str
    output: str | None
    steps: int
    usage: dict[str, Any]
    tool_calls: list[dict[str, Any]]
    pending_approvals: list[dict[str, Any]] = field(default_factory=list)
    compactions: list[dict[str, Any]] = field(default_factory=list)
    subagent_runs: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    cost: float | None = None
    duration_ms: int = 0

    @property
    def total_tokens(self) -> int:
        return int(self.usage.get("input_tokens", 0)) + int(self.usage.get("output_tokens", 0))

    @property
    def succeeded(self) -> bool:
        return self.status == HarnessStateStatus.COMPLETED.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "agent": self.agent,
            "status": self.status,
            "mission_id": self.mission_id,
            "trace_id": self.trace_id,
            "output": self.output,
            "steps": self.steps,
            "usage": {**self.usage, "total_tokens": self.total_tokens},
            "cost": self.cost,
            "duration_ms": self.duration_ms,
            "tool_calls": self.tool_calls,
            "pending_approvals": self.pending_approvals,
            "compactions": self.compactions,
            "subagent_runs": self.subagent_runs,
            "error": self.error,
        }


class AgentCatalog:
    """Named agents that the API, worker and domains can run."""

    def __init__(self, agents: tuple[AgentSpec, ...] | list[AgentSpec] = ()) -> None:
        self._agents: dict[str, AgentSpec] = {}
        for agent in agents:
            self.register(agent)

    def register(self, agent: AgentSpec, *, replace_existing: bool = False) -> None:
        if agent.name in self._agents and not replace_existing:
            raise ValueError(f"Agent '{agent.name}' is already registered.")
        self._agents[agent.name] = agent

    def get(self, name: str) -> AgentSpec:
        try:
            return self._agents[name.strip().lower()]
        except KeyError:
            raise LookupError(f"Unknown agent '{name}'.") from None

    def list(self) -> list[AgentSpec]:
        return list(self._agents.values())

    def __contains__(self, name: str) -> bool:
        return name.strip().lower() in self._agents


class AgentRunner:
    def __init__(
        self,
        *,
        llm: LLMGenerate,
        store: HarnessStatePort,
        catalog: AgentCatalog | None = None,
        approval_service: ToolApprovalService | None = None,
        retry_policy: RetryPolicy | None = None,
        summarizer: Summarizer | None = None,
        pricing: dict[str, ModelPricing] | None = None,
        max_subagent_depth: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.llm = llm
        self.store = store
        self.checkpoints = CheckpointService(store)
        self.catalog = catalog or AgentCatalog()
        self.approval_service = approval_service
        self.retry_policy = retry_policy
        self.summarizer = summarizer or LLMSummarizer(llm)
        self.pricing = pricing
        self.max_subagent_depth = max_subagent_depth
        self.sleep = sleep

    # ------------------------------------------------------------------ API
    def run(
        self,
        agent: AgentSpec | str,
        input: str | list[LLMMessage] | tuple[LLMMessage, ...],
        *,
        context: ExecutionContext,
        metadata: dict[str, Any] | None = None,
    ) -> AgentRunResult:
        spec = self._spec(agent)
        if isinstance(input, str):
            messages = [LLMMessage(role="user", content=input)]
        else:
            messages = [m for m in input if m.role != "system"]
            extra_system = "\n\n".join(m.content for m in input if m.role == "system")
            if extra_system:
                messages.insert(0, LLMMessage(role="system", content=extra_system))
        if not messages:
            raise ValueError("Agent input must contain at least one message.")
        harness = self._harness(spec)
        state = harness.start(
            context=context,
            data=new_run_data(spec, messages),
            metadata={**(metadata or {}), "agent": spec.name, DEPTH_KEY: int(context.metadata.get(DEPTH_KEY, 0))},
        )
        return self._drive(harness, spec, state, context)

    def get(self, run_id: str, *, tenant_id: str) -> AgentRunResult | None:
        state = self.store.get(run_id, tenant_id=tenant_id)
        if state is None or "agent" not in state.data:
            return None
        return self._result(state)

    def resume(self, run_id: str, *, tenant_id: str, user_id: str | None = None) -> AgentRunResult:
        state = self._load(run_id, tenant_id)
        spec = self._spec(state.data["agent"])
        context = self._context_for(state, user_id=user_id)
        if state.status in {HarnessStateStatus.COMPLETED, HarnessStateStatus.CANCELLED}:
            return self._result(state)
        if self._waiting_for_humans(state):
            return self._result(state)
        harness = self._harness(spec)
        return self._drive(harness, spec, state, context)

    def decide_approval(
        self,
        run_id: str,
        approval_id: str,
        *,
        approved: bool,
        decided_by: str,
        tenant_id: str,
        reason: str | None = None,
        resume: bool = True,
    ) -> AgentRunResult:
        if self.approval_service is None:
            raise RuntimeError("No approval service configured.")
        state = self._load(run_id, tenant_id)
        if approval_id not in (state.data.get("approvals") or {}).values():
            raise LookupError("Approval does not belong to this run.")
        self.approval_service.decide(
            approval_id=approval_id,
            tenant_id=tenant_id,
            approved=approved,
            decided_by=decided_by,
            reason=reason,
        )
        if not resume:
            return self._result(self._load(run_id, tenant_id))
        return self.resume(run_id, tenant_id=tenant_id)

    def cancel(self, run_id: str, *, tenant_id: str, reason: str | None = None) -> AgentRunResult:
        state = self._load(run_id, tenant_id)
        spec = self._spec(state.data["agent"])
        cancelled = self._harness(spec).cancel(context=self._context_for(state), state=state, reason=reason)
        return self._result(cancelled)

    # ------------------------------------------------------------ internals
    def _spec(self, agent: AgentSpec | str) -> AgentSpec:
        return agent if isinstance(agent, AgentSpec) else self.catalog.get(agent)

    def _load(self, run_id: str, tenant_id: str) -> HarnessState:
        state = self.store.get(run_id, tenant_id=tenant_id)
        if state is None or "agent" not in state.data:
            raise LookupError("Agent run not found.")
        return state

    @staticmethod
    def _context_for(state: HarnessState, *, user_id: str | None = None) -> ExecutionContext:
        return ExecutionContext(
            mission_id=state.mission_id,
            trace_id=state.trace_id,
            tenant_id=state.tenant_id,
            user_id=user_id,
            agent_id=state.data.get("agent"),
            metadata={DEPTH_KEY: int(state.metadata.get(DEPTH_KEY, 0))},
        )

    def _waiting_for_humans(self, state: HarnessState) -> bool:
        if state.status is not HarnessStateStatus.SUSPENDED or not state.data.get("pending_tool_calls"):
            return False
        if self.approval_service is None:
            return False
        call_id = state.data["pending_tool_calls"][0]["id"]
        approval_id = (state.data.get("approvals") or {}).get(call_id)
        if approval_id is None:
            return False
        approval = self.approval_service.store.get(approval_id, tenant_id=state.tenant_id)
        return approval is not None and approval.status is ApprovalStatus.PENDING

    def _harness(self, spec: AgentSpec) -> AgentHarness:
        compactor = (
            ContextCompactor(summarizer=self.summarizer, policy=spec.compaction)
            if spec.compaction is not None
            else None
        )
        tools = tuple(spec.tools) + tuple(self._delegation_tool(sub) for sub in spec.subagents)
        executor = AgentLoopExecutor(
            agent=spec,
            llm=self.llm,
            tools=tools,
            approval_service=self.approval_service,
            compactor=compactor,
        )
        return AgentHarness(
            checkpoints=self.checkpoints,
            executor=executor,
            policy=HarnessPolicy(max_iterations=spec.max_steps),
            retry_policy=self.retry_policy,
        )

    def _drive(self, harness: AgentHarness, spec: AgentSpec, state: HarnessState, context: ExecutionContext) -> AgentRunResult:
        runnable = {HarnessStateStatus.CREATED, HarnessStateStatus.RUNNING, HarnessStateStatus.SUSPENDED, HarnessStateStatus.FAILED}
        first = True
        while state.status in runnable:
            if not first and state.status is HarnessStateStatus.SUSPENDED:
                break
            first = False
            try:
                state = harness.run_iteration(context=context, state=state)
            except Exception:
                state = self.store.get(state.state_id, tenant_id=state.tenant_id) or state
                if state.metadata.get("termination_reason") == "max_iterations_reached":
                    break
                if state.status is HarnessStateStatus.FAILED and state.metadata.get("retry_should_retry"):
                    self.sleep(float(state.metadata.get("retry_delay_seconds") or 0.0))
                    continue
                break
        return self._result(state)

    def _result(self, state: HarnessState) -> AgentRunResult:
        data = state.data
        usage = dict(data.get("usage") or {})
        pending: list[dict[str, Any]] = []
        approvals = data.get("approvals") or {}
        for call in data.get("pending_tool_calls") or ():
            approval_id = approvals.get(call["id"])
            if approval_id is not None:
                pending.append({"approval_id": approval_id, "tool_call_id": call["id"], "tool_name": call["name"], "arguments": call.get("arguments") or {}})
        error = None
        if state.status is HarnessStateStatus.FAILED:
            reason = state.metadata.get("termination_reason")
            error = (
                f"Step limit reached ({state.iteration})."
                if reason == "max_iterations_reached"
                else f"{state.metadata.get('last_error_type', 'Error')}: {state.metadata.get('last_error', '')}"
            )
        return AgentRunResult(
            run_id=state.state_id,
            agent=str(data.get("agent")),
            status=state.status.value,
            tenant_id=state.tenant_id,
            mission_id=state.mission_id,
            trace_id=state.trace_id,
            output=data.get("final_output"),
            steps=state.iteration,
            usage=usage,
            tool_calls=list(data.get("tool_log") or ()),
            pending_approvals=pending,
            compactions=list(data.get("compactions") or ()),
            subagent_runs=list(data.get("subagent_runs") or ()),
            error=error,
            cost=estimate_cost(usage, self.pricing),
            duration_ms=max(0, int((state.updated_at - state.created_at).total_seconds() * 1000)),
        )

    def _delegation_tool(self, sub: AgentSpec) -> FunctionTool:
        runner = self

        def delegate(task: str, context: ToolExecutionContext) -> SubAgentOutcome:
            parent: ExecutionContext | None = context.metadata.get("execution_context")
            depth = int(parent.metadata.get(DEPTH_KEY, 0)) if parent is not None else 0
            if depth + 1 > runner.max_subagent_depth:
                raise RuntimeError(f"Sub-agent depth limit ({runner.max_subagent_depth}) reached.")
            child = ExecutionContext(
                # Same mission as the parent: sub-agents share its token budget.
                mission_id=context.mission_id or (parent.mission_id if parent is not None else str(uuid4())),
                trace_id=context.trace_id or str(uuid4()),
                tenant_id=parent.tenant_id if parent is not None else context.tenant_id,
                user_id=parent.user_id if parent is not None else None,
                parent_span_id=context.metadata.get("tool_call_id"),
                correlation_id=context.metadata.get("run_id"),
                metadata={DEPTH_KEY: depth + 1},
            )
            if parent is not None:
                child = replace(child, policy_context=dict(parent.policy_context), budget=dict(parent.budget))
            result = runner.run(sub, task, context=child, metadata={"parent_run_id": context.metadata.get("run_id")})
            output = result.output if result.succeeded else f"Sub-agent '{sub.name}' ended with status {result.status}: {result.error or 'no output'} (run {result.run_id})."
            return SubAgentOutcome(output=output or "", run_id=result.run_id, status=result.status, usage=result.usage, steps=result.steps)

        delegate.__doc__ = sub.description or f"Délègue une sous-tâche à l'agent '{sub.name}'."
        return FunctionTool.from_callable(
            delegate,
            name=f"delegate_to_{sub.name}",
            description=(sub.description or f"Délègue une sous-tâche autonome à l'agent spécialisé '{sub.name}'.")
            + " Argument `task` : la consigne complète et autonome pour le sous-agent.",
            metadata={"kind": "subagent", "agent": sub.name},
        )
