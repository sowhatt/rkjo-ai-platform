"""Anthropic (Claude) adapter for the RKJO LLM port, on the official SDK."""

from __future__ import annotations

from time import perf_counter
from typing import Any

import anthropic

from rkjo_kernel.llm.models import (
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMToolCall,
    LLMUsage,
)

EFFORT_LEVELS = {"low", "medium", "high", "xhigh", "max"}


class AnthropicLLMAdapter:
    """Messages API adapter with tool use.

    Claude's assistant turns are returned with their raw content blocks in
    ``provider_state`` (thinking included). The harness stores them on the
    assistant message and this adapter replays them unchanged, which the API
    requires for multi-turn tool loops on the same model.
    """

    provider = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        default_model: str = "claude-opus-5-5",
        default_max_tokens: int = 4096,
        effort: str | None = None,
        require_usage: bool = False,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        base_url: str | None = None,
        client: Any | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must not be empty.")
        if not default_model.strip():
            raise ValueError("default_model must not be empty.")
        if default_max_tokens <= 0:
            raise ValueError("default_max_tokens must be greater than 0.")
        if effort is not None and effort not in EFFORT_LEVELS:
            raise ValueError("effort must be low, medium, high, xhigh or max.")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0.")
        if max_retries < 0:
            raise ValueError("max_retries must not be negative.")

        self.default_model = default_model.strip()
        self.default_max_tokens = default_max_tokens
        self.effort = effort
        self.require_usage = require_usage
        self._owns_client = client is None
        self.client = client or anthropic.Anthropic(
            api_key=api_key,
            timeout=timeout_seconds,
            max_retries=max_retries,
            **({"base_url": base_url} if base_url else {}),
        )

    def close(self) -> None:
        if self._owns_client:
            self._owns_client = False
            self.client.close()

    def generate(self, request: LLMRequest) -> LLMResponse:
        model = request.model or self.default_model
        system = "\n\n".join(m.content for m in request.messages if m.role == "system" and m.content.strip())

        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": request.max_output_tokens or self.default_max_tokens,
            "messages": self._messages(request.messages, model),
        }
        if system:
            kwargs["system"] = system
        if request.tools:
            kwargs["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in request.tools
            ]
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}

        started = perf_counter()
        response = self.client.messages.create(**kwargs)
        latency_ms = int((perf_counter() - started) * 1000)

        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason == "refusal":
            raise RuntimeError("Anthropic declined the request (stop_reason=refusal).")

        blocks = list(getattr(response, "content", None) or ())
        content = "".join(getattr(b, "text", "") for b in blocks if getattr(b, "type", None) == "text").strip()
        tool_calls = tuple(
            LLMToolCall(id=str(b.id), name=str(b.name), arguments=_as_object(getattr(b, "input", None)))
            for b in blocks
            if getattr(b, "type", None) == "tool_use"
        )
        if not content and not tool_calls:
            if stop_reason == "max_tokens":
                raise RuntimeError(
                    "Anthropic hit max_tokens before answering; raise RKJO_LLM_MAX_OUTPUT_TOKENS "
                    "or lower RKJO_LLM_EFFORT."
                )
            raise RuntimeError("LLM provider returned empty output.")

        usage = getattr(response, "usage", None)
        input_tokens = sum(
            v for v in (
                getattr(usage, "input_tokens", 0),
                getattr(usage, "cache_read_input_tokens", 0),
                getattr(usage, "cache_creation_input_tokens", 0),
            )
            if type(v) is int
        ) if usage is not None else 0
        output_tokens = getattr(usage, "output_tokens", 0) if usage is not None else 0
        if self.require_usage and any(type(v) is not int or v <= 0 for v in (input_tokens, output_tokens)):
            raise RuntimeError("Anthropic usage is missing or invalid; call remains charged.")

        return LLMResponse(
            content=content,
            provider=self.provider,
            model=model,
            usage=LLMUsage(input_tokens=input_tokens or 0, output_tokens=output_tokens or 0),
            latency_ms=latency_ms,
            metadata={"trace_id": request.trace_id, "tenant_id": request.tenant_id, "stop_reason": stop_reason},
            tool_calls=tool_calls,
            provider_state={
                "provider": self.provider,
                "model": model,
                "content": [_block_to_dict(b) for b in blocks],
            },
        )

    def _messages(self, messages: tuple[LLMMessage, ...], model: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []

        def add(role: str, blocks: list[dict[str, Any]]) -> None:
            # The API expects alternating turns; merge consecutive same-role ones
            # (e.g. several tool results answer one assistant turn).
            if out and out[-1]["role"] == role:
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": role, "content": blocks})

        for message in messages:
            if message.role == "system":
                continue
            if message.role == "tool":
                add("user", [{"type": "tool_result", "tool_use_id": message.tool_call_id,
                              "content": message.content or "(empty)"}])
                continue
            if message.role == "assistant":
                state = message.provider_state or {}
                if state.get("provider") == self.provider and state.get("model") == model and state.get("content"):
                    add("assistant", [dict(block) for block in state["content"]])
                    continue
                blocks: list[dict[str, Any]] = []
                if message.content.strip():
                    blocks.append({"type": "text", "text": message.content})
                for call in message.tool_calls:
                    blocks.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments})
                add("assistant", blocks)
                continue
            add("user", [{"type": "text", "text": message.content}])
        return out


def _as_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    return {"__invalid_json__": str(value)}


def _block_to_dict(block: Any) -> dict[str, Any]:
    if isinstance(block, dict):
        return dict(block)
    dump = getattr(block, "model_dump", None)
    if callable(dump):
        return dump(mode="json", exclude_none=True)
    return dict(vars(block))
