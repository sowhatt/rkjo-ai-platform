"""Adapter for any OpenAI Chat Completions compatible endpoint.

Covers Mistral, Gemini (OpenAI compatibility layer), Groq, OpenRouter,
DeepSeek, Together, a hosted vLLM or Ollama, etc. The provider name is
whatever the operator configured, so the ledger and policies see e.g.
``mistral`` rather than a generic label.
"""

from __future__ import annotations

import json
from time import perf_counter
from typing import Any
from uuid import uuid4

from openai import OpenAI

from rkjo_kernel.llm.models import (
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMToolCall,
    LLMUsage,
)


class ChatCompletionsLLMAdapter:
    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        api_key: str,
        default_model: str,
        require_usage: bool = False,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        default_headers: dict[str, str] | None = None,
        client: Any | None = None,
    ) -> None:
        if not provider.strip():
            raise ValueError("provider must not be empty.")
        if not base_url.strip():
            raise ValueError("base_url must not be empty.")
        if not default_model.strip():
            raise ValueError("default_model must not be empty.")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0.")
        if max_retries < 0:
            raise ValueError("max_retries must not be negative.")

        self.provider = provider.strip().lower()
        self.base_url = base_url.strip().rstrip("/")
        self.default_model = default_model.strip()
        self.require_usage = require_usage
        self._owns_client = client is None
        self.client = client or OpenAI(
            api_key=api_key or "unused",
            base_url=self.base_url,
            timeout=timeout_seconds,
            max_retries=max_retries,
            default_headers=default_headers or None,
        )

    def close(self) -> None:
        if self._owns_client:
            self._owns_client = False
            self.client.close()

    def generate(self, request: LLMRequest) -> LLMResponse:
        model = request.model or self.default_model
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [self._message(m) for m in request.messages],
        }
        if request.max_output_tokens is not None:
            kwargs["max_tokens"] = request.max_output_tokens
        if request.tools:
            kwargs["tools"] = [
                {"type": "function",
                 "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in request.tools
            ]

        started = perf_counter()
        response = self.client.chat.completions.create(**kwargs)
        latency_ms = int((perf_counter() - started) * 1000)

        choices = getattr(response, "choices", None) or []
        if not choices:
            raise RuntimeError("LLM provider returned no choices.")
        message = choices[0].message
        content = _text(getattr(message, "content", None)).strip()
        tool_calls = tuple(self._tool_call(c) for c in (getattr(message, "tool_calls", None) or ()))
        if not content and not tool_calls:
            reason = getattr(choices[0], "finish_reason", None)
            raise RuntimeError(f"LLM provider returned empty output (finish_reason={reason}).")

        usage = getattr(response, "usage", None)
        input_tokens = getattr(usage, "prompt_tokens", 0) if usage is not None else 0
        output_tokens = getattr(usage, "completion_tokens", 0) if usage is not None else 0
        if self.require_usage and any(type(v) is not int or v <= 0 for v in (input_tokens, output_tokens)):
            raise RuntimeError(f"{self.provider} usage is missing or invalid; call remains charged.")

        return LLMResponse(
            content=content,
            provider=self.provider,
            model=model,
            usage=LLMUsage(input_tokens=input_tokens or 0, output_tokens=output_tokens or 0),
            latency_ms=latency_ms,
            metadata={"trace_id": request.trace_id, "tenant_id": request.tenant_id},
            tool_calls=tool_calls,
        )

    @staticmethod
    def _message(message: LLMMessage) -> dict[str, Any]:
        if message.role == "tool":
            return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}
        if message.role == "assistant" and message.tool_calls:
            return {
                "role": "assistant",
                "content": message.content or None,
                "tool_calls": [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                    for c in message.tool_calls
                ],
            }
        return {"role": message.role, "content": message.content}

    @staticmethod
    def _tool_call(call: Any) -> LLMToolCall:
        function = getattr(call, "function", None)
        raw = getattr(function, "arguments", None) or "{}"
        try:
            arguments = json.loads(raw) if isinstance(raw, str) else dict(raw)
        except (TypeError, ValueError):
            arguments = {"__invalid_json__": str(raw)}
        if not isinstance(arguments, dict):
            arguments = {"__invalid_json__": str(raw)}
        # Some compatibility layers omit ids; the harness needs one per call.
        call_id = str(getattr(call, "id", None) or f"call_{uuid4().hex[:24]}")
        return LLMToolCall(id=call_id, name=str(getattr(function, "name", "")), arguments=arguments)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    # Some providers return a list of content parts.
    parts = []
    for part in value:
        text = part.get("text") if isinstance(part, dict) else getattr(part, "text", None)
        if text:
            parts.append(str(text))
    return "".join(parts)
