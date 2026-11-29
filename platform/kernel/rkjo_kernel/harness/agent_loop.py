"""LLM <-> tool-calling loop executed inside the durable AgentHarness.

One harness iteration = one model call followed by the execution of every
tool call it requested. Each iteration is checkpointed by ``AgentHarness``,
so a run can crash, be resumed, or wait for a human approval and continue.
Tool execution is at-least-once: a crash in the middle of an iteration
re-executes that iteration's tools on resume.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Protocol

from rkjo_kernel.harness.compaction import CompactionPolicy, ContextCompactor
from rkjo_kernel.harness.conversation import (
    message_to_dict,
    messages_from_dicts,
    messages_to_dicts,
)
from rkjo_kernel.harness.function_tools import (
    FunctionTool,
    as_function_tool,
    register_function_tools,
    serialize_tool_output,
)
from rkjo_kernel.harness.runtime import HarnessIterationResult
from rkjo_kernel.harness.state import HarnessState
from rkjo_kernel.llm.models import (
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMToolCall,
)
from rkjo_kernel.mission.execution_context import ExecutionContext
from rkjo_kernel.registry.capability import AgentCapability
from rkjo_kernel.tools.approval import ApprovalStatus, ToolApprovalService
from rkjo_kernel.tools.context import ToolExecutionContext
from rkjo_kernel.tools.invoker import ToolInvoker
from rkjo_kernel.tools.registry import ToolRegistry


class LLMGenerate(Protocol):
    """``LLMGateway`` / ``ConfiguredLLMGateway`` compatible port."""

    def generate(self, request: LLMRequest, *, context: ExecutionContext) -> LLMResponse: ...


@dataclass(frozen=True)
class AgentSpec:
    """Declarative definition of an agent."""

    name: str
    instructions: str
    tools: tuple[Any, ...] = ()
    description: str = ""
    model: str | None = None
    max_steps: int = 20
    max_output_tokens: int | None = None
    max_tool_output_chars: int = 20_000
    compaction: CompactionPolicy | None = field(default_factory=CompactionPolicy)
    subagents: tuple["AgentSpec", ...] = ()

    def __post_init__(self) -> None:
        normalized = self.name.strip().lower()
        if not normalized or " " in normalized:
            raise ValueError("AgentSpec name must be a non-empty identifier.")
        if not self.instructions.strip():
            raise ValueError("AgentSpec instructions must not be empty.")
        if self.max_steps < 1:
            raise ValueError("AgentSpec max_steps must be >= 1.")
        object.__setattr__(self, "name", normalized)
        object.__setattr__(self, "tools", tuple(as_function_tool(t) for t in self.tools))
        object.__setattr__(self, "subagents", tuple(self.subagents))

    @property
    def capability_name(self) -> str:
        return f"agent.{self.name}"


@dataclass(frozen=True)
class SubAgentOutcome:
    """Returned by delegation tools so usage can roll up into the parent."""

    output: str
    run_id: str
    status: str
    usage: dict[str, Any]
    steps: int


def new_run_data(agent: AgentSpec, messages: list[LLMMessage]) -> dict[str, Any]:
    return {
        "agent": agent.name,
        "messages": messages_to_dicts(messages),
        "pending_tool_calls": [],
        "approvals": {},
        "usage": {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0, "by_model": {}},
        "tool_log": [],
        "compactions": [],
        "subagent_runs": [],
        "final_output": None,
    }


def _add_usage(usage: dict[str, Any], *, model: str, input_tokens: int, output_tokens: int, calls: int = 1) -> None:
    usage["input_tokens"] = int(usage.get("input_tokens", 0)) + input_tokens
    usage["output_tokens"] = int(usage.get("output_tokens", 0)) + output_tokens
    usage["llm_calls"] = int(usage.get("llm_calls", 0)) + calls
    per_model = usage.setdefault("by_model", {}).setdefault(model, {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0})
    per_model["input_tokens"] += input_tokens
    per_model["output_tokens"] += output_tokens
    per_model["llm_calls"] += calls


def _merge_usage(target: dict[str, Any], other: dict[str, Any]) -> None:
    for model, numbers in (other.get("by_model") or {}).items():
        _add_usage(
            target,
            model=model,
            input_tokens=int(numbers.get("input_tokens", 0)),
            output_tokens=int(numbers.get("output_tokens", 0)),
            calls=int(numbers.get("llm_calls", 0)),
        )


class AgentLoopExecutor:
    """``HarnessExecutor`` running the model/tool loop for one ``AgentSpec``."""

    def __init__(
        self,
        *,
        agent: AgentSpec,
        llm: LLMGenerate,
        tools: tuple[FunctionTool, ...] | None = None,
        approval_service: ToolApprovalService | None = None,
        compactor: ContextCompactor | None = None,
    ) -> None:
        self.agent = agent
        self.llm = llm
        self.tools = {t.name: t for t in (tools if tools is not None else agent.tools)}
        self.approval_service = approval_service
        self.compactor = compactor
        self.registry = ToolRegistry()
        register_function_tools(self.registry, tuple(self.tools.values()))
        self.invoker = ToolInvoker(self.registry, approval_service=approval_service)
        self.capability = AgentCapability(
            name=agent.capability_name,
            description=agent.description or agent.name,
            tools=sorted(self.tools),
        )

    # HarnessExecutor protocol
    def __call__(self, *, state: HarnessState, context: ExecutionContext) -> HarnessIterationResult:
        data = deepcopy(state.data)
        messages = messages_from_dicts(data["messages"])
        pending = [dict(item) for item in data.get("pending_tool_calls") or ()]
        step = state.iteration + 1

        if not pending:
            messages = self._maybe_compact(messages, data, context, step)
            response = self.llm.generate(self._request(messages), context=context)
            _add_usage(
                data["usage"],
                model=response.model,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
            )
            assistant = LLMMessage(role="assistant", content=response.content, tool_calls=response.tool_calls,
                                   provider_state=response.provider_state)
            messages.append(assistant)
            data["messages"].append(message_to_dict(assistant))
            if not response.tool_calls:
                data["final_output"] = response.content
                return HarnessIterationResult(output=response.content, data=data, completed=True)
            pending = message_to_dict(assistant)["tool_calls"]

        while pending:
            call = LLMToolCall(id=pending[0]["id"], name=pending[0]["name"], arguments=pending[0].get("arguments") or {})
            outcome = self._execute(call, data, state, context, step)
            if outcome is None:  # waiting for a human decision
                data["pending_tool_calls"] = pending
                return HarnessIterationResult(output=None, data=data, suspended=True)
            pending.pop(0)
            tool_message = LLMMessage(role="tool", content=outcome, tool_call_id=call.id, name=call.name)
            data["messages"].append(message_to_dict(tool_message))

        data["pending_tool_calls"] = []
        return HarnessIterationResult(output=None, data=data)

    def _request(self, messages: list[LLMMessage]) -> LLMRequest:
        return LLMRequest(
            messages=(LLMMessage(role="system", content=self.agent.instructions), *messages),
            model=self.agent.model,
            max_output_tokens=self.agent.max_output_tokens,
            tools=tuple(t.spec() for t in self.tools.values()),
            metadata={"agent": self.agent.name},
        )

    def _maybe_compact(self, messages, data, context, step) -> list[LLMMessage]:
        if self.compactor is None or not self.compactor.needs_compaction(messages):
            return messages
        result = self.compactor.compact(messages, context=context)
        if not result.compacted:
            return messages
        if result.summary_response is not None:
            r = result.summary_response
            _add_usage(data["usage"], model=r.model, input_tokens=r.usage.input_tokens, output_tokens=r.usage.output_tokens)
        data["messages"] = messages_to_dicts(result.messages)
        data["compactions"].append({"step": step, **result.as_record()})
        return result.messages

    def _execute(self, call, data, state, context, step) -> str | None:
        started = perf_counter()
        entry: dict[str, Any] = {"id": call.id, "name": call.name, "arguments": call.arguments, "step": step}
        tool = self.tools.get(call.name.strip().lower())
        tool_context = ToolExecutionContext(
            tenant_id=state.tenant_id,
            agent_name=self.agent.name,
            capability_name=self.capability.name,
            mission_id=state.mission_id,
            trace_id=state.trace_id,
            correlation_id=call.id,
            metadata={"execution_context": context, "run_id": state.state_id, "tool_call_id": call.id},
        )
        if tool is None:
            return self._finish(entry, data, started, ok=False, error=f"Unknown tool '{call.name}'. Available: {', '.join(sorted(self.tools)) or 'none'}.")

        if tool.requires_approval:
            approval_id = data["approvals"].get(call.id)
            if self.approval_service is None:
                return self._finish(entry, data, started, ok=False, error=f"Tool '{tool.name}' requires human approval but no approval service is configured.")
            if approval_id is None:
                approval = self.approval_service.request(
                    tenant_id=state.tenant_id,
                    tool_name=tool.name,
                    mission_id=state.mission_id,
                    trace_id=state.trace_id,
                    requested_by=f"agent:{self.agent.name}",
                    metadata={"run_id": state.state_id, "tool_call_id": call.id, "arguments": call.arguments},
                )
                data["approvals"][call.id] = approval.approval_id
                return None
            approval = self.approval_service.store.get(approval_id, tenant_id=state.tenant_id)
            if approval is None or approval.status is ApprovalStatus.PENDING:
                return None
            if approval.status is ApprovalStatus.REJECTED:
                entry["approval_id"] = approval_id
                reason = f" Reason: {approval.reason}" if approval.reason else ""
                return self._finish(entry, data, started, ok=False, error=f"A human rejected this call to '{tool.name}'.{reason}")
            entry["approval_id"] = approval_id
            # Authorize against the exact tenant/mission/trace of the run (the
            # tool context normalizes tenant ids to lower case).
            if not self.approval_service.authorize(
                approval_id=approval_id,
                tenant_id=state.tenant_id,
                tool_name=tool.name,
                mission_id=state.mission_id,
                trace_id=state.trace_id,
            ):
                return self._finish(entry, data, started, ok=False, error=f"Approval {approval_id} does not authorize this call.")
            tool_context = tool_context.model_copy(update={"metadata": {**tool_context.metadata, "approval_id": approval_id}})
            result = self.invoker.invoke(tool.name, dict(call.arguments), tool_context)
        else:
            result = self.invoker.invoke_authorized(
                capability=self.capability,
                tool_name=tool.name,
                payload=dict(call.arguments),
                context=tool_context,
            )
        if not result.success:
            return self._finish(entry, data, started, ok=False, error=result.error or "Tool failed.")
        output = result.output
        if isinstance(output, SubAgentOutcome):
            _merge_usage(data["usage"], output.usage)
            data["subagent_runs"].append({"tool_call_id": call.id, "agent": tool.name, "run_id": output.run_id, "status": output.status, "steps": output.steps})
            entry["subagent_run_id"] = output.run_id
            output = output.output
        if "rag" in tool.tags and isinstance(output, dict):
            from rkjo_kernel.rag.rag_answering import source_excerpt

            entry["sources"] = [
                {**{key: item.get(key) for key in ("citation", "document_id", "chunk_id", "score", "page_number",
                                                   "filename")},
                 "excerpt": source_excerpt(item.get("content"))}
                for item in output.get("results") or ()
                if isinstance(item, dict)
            ]
        text = serialize_tool_output(output)
        if len(text) > self.agent.max_tool_output_chars:
            text = text[: self.agent.max_tool_output_chars] + f"\n[…tronqué, {len(text)} caractères au total]"
        return self._finish(entry, data, started, ok=True, output=text)

    @staticmethod
    def _finish(entry, data, started, *, ok: bool, output: str | None = None, error: str | None = None) -> str:
        entry.update({
            "ok": ok,
            "duration_ms": int((perf_counter() - started) * 1000),
            "output_preview": (output or "")[:500] if ok else None,
            "error": error,
        })
        data["tool_log"].append(entry)
        return output if ok and output is not None else f"ERROR: {error}"
