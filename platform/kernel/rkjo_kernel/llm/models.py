"""Provider-neutral models for RKJO LLM execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy
from typing import Any


@dataclass(frozen=True, slots=True)
class LLMToolSpec:
    """A function tool declared to the model (JSON-schema parameters)."""

    name: str
    description: str
    parameters: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("LLMToolSpec name must not be empty.")
        object.__setattr__(self, "parameters", deepcopy(self.parameters))


@dataclass(frozen=True, slots=True)
class LLMToolCall:
    """A tool invocation requested by the model."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("LLMToolCall id must not be empty.")
        if not self.name.strip():
            raise ValueError("LLMToolCall name must not be empty.")
        if not isinstance(self.arguments, dict):
            raise ValueError("LLMToolCall arguments must be an object.")
        object.__setattr__(self, "arguments", deepcopy(self.arguments))


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: str
    content: str = ""
    tool_calls: tuple[LLMToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None
    # Opaque provider payload replayed verbatim on the next turn (e.g. the
    # Anthropic content blocks, thinking included, of an assistant turn).
    provider_state: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        normalized_role = self.role.strip().lower()

        if normalized_role not in {
            "system",
            "user",
            "assistant",
            "tool",
        }:
            raise ValueError(
                "LLMMessage role must be system, user, assistant, or tool."
            )

        if self.tool_calls and normalized_role != "assistant":
            raise ValueError(
                "Only assistant messages may carry tool calls."
            )

        if normalized_role == "tool" and not (
            self.tool_call_id and self.tool_call_id.strip()
        ):
            raise ValueError(
                "Tool messages require a tool_call_id."
            )

        if not self.content.strip() and not self.tool_calls:
            raise ValueError(
                "LLMMessage content must not be empty."
            )

        object.__setattr__(self, "role", normalized_role)
        object.__setattr__(self, "tool_calls", tuple(self.tool_calls))
        if self.provider_state is not None:
            if normalized_role != "assistant":
                raise ValueError("Only assistant messages may carry provider_state.")
            object.__setattr__(self, "provider_state", deepcopy(self.provider_state))


@dataclass(frozen=True, slots=True)
class LLMRequest:
    messages: tuple[LLMMessage, ...]
    model: str | None = None
    tenant_id: str | None = None
    trace_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    max_output_tokens: int | None = None
    tools: tuple[LLMToolSpec, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "tools", tuple(self.tools))
        names = [tool.name for tool in self.tools]
        if len(names) != len(set(names)):
            raise ValueError("LLMRequest tool names must be unique.")
        if self.max_output_tokens is not None and (type(self.max_output_tokens) is not int or self.max_output_tokens <= 0):
            raise ValueError("max_output_tokens must be a positive integer.")
        if not self.messages:
            raise ValueError(
                "LLMRequest messages must not be empty."
            )

        if self.model is not None and not self.model.strip():
            raise ValueError(
                "LLMRequest model must not be empty."
            )


@dataclass(frozen=True, slots=True)
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __post_init__(self) -> None:
        if self.input_tokens < 0:
            raise ValueError(
                "input_tokens must not be negative."
            )

        if self.output_tokens < 0:
            raise ValueError(
                "output_tokens must not be negative."
            )

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True, slots=True)
class LLMResponse:
    content: str
    provider: str
    model: str
    usage: LLMUsage = field(default_factory=LLMUsage)
    latency_ms: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    tool_calls: tuple[LLMToolCall, ...] = ()
    # See LLMMessage.provider_state: copy it onto the assistant message.
    provider_state: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tool_calls", tuple(self.tool_calls))
        if self.provider_state is not None:
            object.__setattr__(self, "provider_state", deepcopy(self.provider_state))
        if not self.content.strip() and not self.tool_calls:
            raise ValueError(
                "LLMResponse content must not be empty."
            )

        if not self.provider.strip():
            raise ValueError(
                "LLMResponse provider must not be empty."
            )

        if not self.model.strip():
            raise ValueError(
                "LLMResponse model must not be empty."
            )

        if self.latency_ms < 0:
            raise ValueError(
                "latency_ms must not be negative."
            )
