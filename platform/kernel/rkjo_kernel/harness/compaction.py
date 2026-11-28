"""Long-context compaction for agent conversations.

When the conversation grows beyond a token threshold, the oldest turns are
replaced by a summary while the system prompt, the original task and the most
recent turns are kept verbatim. Tool-call/tool-result pairs are never split,
so the provider always receives a valid transcript.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol

from rkjo_kernel.harness.conversation import estimate_tokens
from rkjo_kernel.llm.models import LLMMessage, LLMRequest, LLMResponse
from rkjo_kernel.mission.execution_context import ExecutionContext

SUMMARY_PREFIX = "[Résumé des échanges précédents]"

SUMMARY_INSTRUCTIONS = (
    "Tu résumes une conversation d'agent pour qu'il puisse continuer sa tâche. "
    "Conserve : l'objectif, les décisions prises, les faits et résultats d'outils "
    "importants (valeurs, identifiants, erreurs), ce qui reste à faire. "
    "Sois factuel et concis, sans préambule."
)


class Summarizer(Protocol):
    def __call__(
        self,
        messages: list[LLMMessage],
        *,
        context: ExecutionContext,
    ) -> tuple[str, LLMResponse | None]: ...


class LLMGenerate(Protocol):
    def generate(self, request: LLMRequest, *, context: ExecutionContext) -> LLMResponse: ...


def render_transcript(messages: list[LLMMessage], *, max_chars_per_message: int = 2000) -> str:
    lines: list[str] = []
    for message in messages:
        content = message.content
        if len(content) > max_chars_per_message:
            content = content[:max_chars_per_message] + " […]"
        if message.tool_calls:
            calls = ", ".join(f"{c.name}({c.arguments})" for c in message.tool_calls)
            content = (content + "\n" if content else "") + f"→ appels d'outils : {calls}"
        label = message.role.upper()
        if message.role == "tool":
            label = f"TOOL[{message.name or message.tool_call_id}]"
        lines.append(f"{label}: {content}")
    return "\n".join(lines)


class LLMSummarizer:
    """Summarize with the same governed LLM gateway as the agent."""

    def __init__(self, llm: LLMGenerate, *, model: str | None = None, max_output_tokens: int = 800) -> None:
        self.llm = llm
        self.model = model
        self.max_output_tokens = max_output_tokens

    def __call__(self, messages: list[LLMMessage], *, context: ExecutionContext) -> tuple[str, LLMResponse | None]:
        response = self.llm.generate(
            LLMRequest(
                messages=(
                    LLMMessage(role="system", content=SUMMARY_INSTRUCTIONS),
                    LLMMessage(role="user", content=render_transcript(messages)),
                ),
                model=self.model,
                max_output_tokens=self.max_output_tokens,
                metadata={"purpose": "context_compaction"},
            ),
            context=context,
        )
        return response.content.strip(), response


def truncating_summarizer(max_chars: int = 4000) -> Callable[..., tuple[str, None]]:
    """Deterministic fallback that needs no LLM call."""

    def summarize(messages: list[LLMMessage], *, context: ExecutionContext) -> tuple[str, None]:
        text = render_transcript(messages, max_chars_per_message=300)
        if len(text) > max_chars:
            text = text[: max_chars // 2] + "\n[…]\n" + text[-max_chars // 2:]
        return text, None

    return summarize


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    max_context_tokens: int = 24_000
    keep_recent_messages: int = 8

    def __post_init__(self) -> None:
        if self.max_context_tokens < 256:
            raise ValueError("max_context_tokens must be >= 256")
        if self.keep_recent_messages < 1:
            raise ValueError("keep_recent_messages must be >= 1")


@dataclass(frozen=True, slots=True)
class CompactionResult:
    messages: list[LLMMessage]
    compacted: bool
    removed_messages: int = 0
    tokens_before: int = 0
    tokens_after: int = 0
    summary_response: LLMResponse | None = None

    def as_record(self) -> dict[str, Any]:
        return {
            "removed_messages": self.removed_messages,
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
        }


class ContextCompactor:
    def __init__(self, *, summarizer: Summarizer, policy: CompactionPolicy | None = None) -> None:
        self.summarizer = summarizer
        self.policy = policy or CompactionPolicy()

    def needs_compaction(self, messages: list[LLMMessage]) -> bool:
        return estimate_tokens(messages) > self.policy.max_context_tokens

    def compact(self, messages: list[LLMMessage], *, context: ExecutionContext) -> CompactionResult:
        before = estimate_tokens(messages)
        if before <= self.policy.max_context_tokens:
            return CompactionResult(messages=list(messages), compacted=False, tokens_before=before, tokens_after=before)

        # Head: leading system messages + first user message (the task).
        head_end = 0
        while head_end < len(messages) and messages[head_end].role == "system":
            head_end += 1
        if head_end < len(messages) and messages[head_end].role == "user":
            head_end += 1

        # Tail: last N messages, moved back so it never starts on a tool result
        # whose assistant tool-call would be summarized away.
        tail_start = max(head_end, len(messages) - self.policy.keep_recent_messages)
        while tail_start > head_end and messages[tail_start].role == "tool":
            tail_start -= 1

        middle = messages[head_end:tail_start]
        if not middle:
            return CompactionResult(messages=list(messages), compacted=False, tokens_before=before, tokens_after=before)

        # Re-compacting folds the previous summary into the new one.
        summary, response = self.summarizer(middle, context=context)
        summary_message = LLMMessage(role="user", content=f"{SUMMARY_PREFIX}\n{summary or '(vide)'}")
        compacted = [*messages[:head_end], summary_message, *messages[tail_start:]]
        return CompactionResult(
            messages=compacted,
            compacted=True,
            removed_messages=len(middle),
            tokens_before=before,
            tokens_after=estimate_tokens(compacted),
            summary_response=response,
        )
