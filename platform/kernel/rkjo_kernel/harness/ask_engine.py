"""Harness-backed engine for the public ``/v1/ask`` and ``/v1/chat`` endpoints.

Contract owned by ``rkjo_kernel.public_api.ask`` (AskRequest/AskResponse/
AskSource). The tenant always comes from the authenticated request, never from
the model or the message content. Selected with ``RKJO_ASK_ENGINE=harness``.
"""

from __future__ import annotations

import os
from typing import Any, Callable, ContextManager
from uuid import uuid4

from rkjo_kernel.harness.runner import AgentRunner, AgentRunResult
from rkjo_kernel.llm.models import LLMMessage
from rkjo_kernel.mission.execution_context import ExecutionContext


class AgentApprovalRequired(PermissionError):
    """The agent is waiting for a human decision before running a tool."""

    def __init__(self, result: AgentRunResult) -> None:
        self.result = result
        self.run_id = result.run_id
        first = result.pending_approvals[0] if result.pending_approvals else {}
        self.approval_id = first.get("approval_id")
        self.tool_name = first.get("tool_name")
        super().__init__(f"Agent run {result.run_id} awaits approval {self.approval_id} for tool '{self.tool_name}'.")


def sources_from_result(result: AgentRunResult) -> list[dict[str, Any]]:
    seen: set[str] = set()
    sources: list[dict[str, Any]] = []
    for call in result.tool_calls:
        for source in call.get("sources") or ():
            key = str(source.get("chunk_id"))
            if key in seen:
                continue
            seen.add(key)
            sources.append(source)
    return sources


def usage_from_result(result: AgentRunResult) -> dict[str, Any]:
    return {
        "input_tokens": int(result.usage.get("input_tokens", 0)),
        "output_tokens": int(result.usage.get("output_tokens", 0)),
        "total_tokens": result.total_tokens,
        "llm_calls": int(result.usage.get("llm_calls", 0)),
        "steps": result.steps,
        "cost": result.cost,
        "run_id": result.run_id,
    }


class HarnessAskEngine:
    def __init__(
        self,
        *,
        runner_factory: Callable[[], ContextManager[AgentRunner]],
        agent: str = "assistant",
    ) -> None:
        self.runner_factory = runner_factory
        self.agent = agent

    def ask(self, request: Any) -> Any:
        from rkjo_kernel.public_api.ask import AskResponse, AskSource

        tenant_id = getattr(request, "tenant_id", None)
        if not tenant_id or not str(tenant_id).strip():
            raise PermissionError("Tenant-bound identity required.")
        messages = [
            LLMMessage(role=str(m.role), content=str(m.content))
            for m in request.messages
            if str(m.role).strip().lower() in {"system", "user", "assistant"} and str(m.content).strip()
        ]
        if not messages or messages[-1].role != "user":
            raise ValueError("The last message must come from the user.")
        conversation_id = getattr(request, "conversation_id", None) or str(uuid4())
        context = ExecutionContext(
            mission_id=f"ask-{uuid4()}",
            tenant_id=str(tenant_id),
            user_id=getattr(request, "subject", None),
            request_id=getattr(request, "request_id", None),
            correlation_id=conversation_id,
            metadata={
                "rag_filters": dict(getattr(request, "metadata_filters", None) or {}),
                "rag_limit": int(getattr(request, "limit", 5) or 5),
                "app_id": getattr(request, "app_id", None),
            },
        )
        with self.runner_factory() as runner:
            result = runner.run(self.agent, messages, context=context, metadata={"conversation_id": conversation_id})
        if result.status == "suspended" and result.pending_approvals:
            raise AgentApprovalRequired(result)
        if not result.succeeded:
            raise RuntimeError(result.error or f"Agent run ended with status {result.status}.")
        return AskResponse(
            answer=result.output or "",
            conversation_id=conversation_id,
            sources=tuple(
                AskSource(
                    citation=index,
                    document_id=str(s.get("document_id")),
                    chunk_id=str(s.get("chunk_id")),
                    score=float(s.get("score") or 0.0),
                    page_number=s.get("page_number"),
                    filename=s.get("filename") or None,
                    excerpt=s.get("excerpt") or None,
                )
                for index, s in enumerate(sources_from_result(result), start=1)
            ),
            tool_calls=tuple(
                {k: c.get(k) for k in ("name", "arguments", "ok", "error", "output_preview", "duration_ms", "step")}
                for c in result.tool_calls
            ),
            usage=usage_from_result(result),
        )


def build_ask_engine() -> HarnessAskEngine:
    from rkjo_kernel.harness.factory import open_agent_runner

    return HarnessAskEngine(
        runner_factory=open_agent_runner,
        agent=os.getenv("RKJO_ASK_AGENT", "assistant").strip() or "assistant",
    )
