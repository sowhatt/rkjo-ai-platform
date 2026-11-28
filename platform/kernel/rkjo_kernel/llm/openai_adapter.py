"""OpenAI adapter for the RKJO LLM port."""

from __future__ import annotations

import json
from time import perf_counter
from typing import Any
from urllib.parse import quote

from openai import OpenAI

from rkjo_kernel.llm.models import (
    LLMRequest,
    LLMResponse,
    LLMToolCall,
    LLMUsage,
)


class OpenAILLMAdapter:
    provider = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        default_model: str = "gpt-5-mini",
        require_usage: bool = False,
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
        client: OpenAI | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError(
                "api_key must not be empty."
            )

        if not default_model.strip():
            raise ValueError(
                "default_model must not be empty."
            )

        if timeout_seconds <= 0:
            raise ValueError(
                "timeout_seconds must be greater than 0."
            )

        if max_retries < 0:
            raise ValueError(
                "max_retries must not be negative."
            )

        self.default_model = default_model

        self.require_usage = require_usage
        self._owns_client = client is None
        self.client = (
            client
            or OpenAI(
                api_key=api_key,
                timeout=timeout_seconds,
                max_retries=max_retries,
            )
        )

    def close(self) -> None:
        if self._owns_client:
            self._owns_client = False
            self.client.close()

    def generate(
        self,
        request: LLMRequest,
    ) -> LLMResponse:
        model = request.model or self.default_model

        instructions = "\n\n".join(
            message.content
            for message in request.messages
            if message.role == "system"
        )

        structured = bool(request.tools) or any(
            message.role == "tool" or message.tool_calls
            for message in request.messages
        )
        if structured:
            conversation: Any = self._input_items(request)
        else:
            conversation = "\n\n".join(
                f"{message.role.upper()}:\n{message.content}"
                for message in request.messages
                if message.role != "system"
            )

        started = perf_counter()

        kwargs = {
            "model": model,
            "store": False,
            "input": conversation,
        }

        if request.max_output_tokens is not None:
            kwargs["max_output_tokens"] = request.max_output_tokens

        if instructions:
            kwargs["instructions"] = instructions

        if request.tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                }
                for tool in request.tools
            ]

        kwargs["extra_headers"] = {"X-RKJO-" + key.replace("_", "-"): quote(str(request.metadata[key]), safe="")
                                   for key in ("tenant_id", "mission_id", "trace_id") if key in request.metadata}
        response = self.client.responses.create(**kwargs)

        latency_ms = int(
            (perf_counter() - started) * 1000
        )

        content = (getattr(response, "output_text", "") or "").strip()
        tool_calls = self._tool_calls(response)

        if not content and not tool_calls:
            raise RuntimeError(
                "LLM provider returned empty output."
            )

        usage = getattr(response, "usage", None)

        input_tokens = (
            getattr(usage, "input_tokens", 0)
            if usage is not None
            else 0
        )

        output_tokens = (
            getattr(usage, "output_tokens", 0)
            if usage is not None
            else 0
        )

        if self.require_usage and any(type(v) is not int or v <= 0 for v in (input_tokens, output_tokens)):
            raise RuntimeError("OpenAI usage is missing or invalid; call remains charged.")
        return LLMResponse(
            content=content,
            provider=self.provider,
            model=model,
            usage=LLMUsage(
                input_tokens=input_tokens or 0,
                output_tokens=output_tokens or 0,
            ),
            latency_ms=latency_ms,
            metadata={
                "trace_id": request.trace_id,
                "tenant_id": request.tenant_id,
            },
            tool_calls=tool_calls,
        )

    @staticmethod
    def _input_items(request: LLMRequest) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == "system":
                continue
            if message.role == "tool":
                items.append({
                    "type": "function_call_output",
                    "call_id": message.tool_call_id,
                    "output": message.content,
                })
                continue
            if message.content.strip():
                items.append({"role": message.role, "content": message.content})
            for call in message.tool_calls:
                items.append({
                    "type": "function_call",
                    "call_id": call.id,
                    "name": call.name,
                    "arguments": json.dumps(call.arguments),
                })
        return items

    @staticmethod
    def _tool_calls(response: Any) -> tuple[LLMToolCall, ...]:
        calls: list[LLMToolCall] = []
        for item in getattr(response, "output", None) or ():
            if getattr(item, "type", None) != "function_call":
                continue
            raw = getattr(item, "arguments", None) or "{}"
            try:
                arguments = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except (TypeError, ValueError):
                arguments = {"__invalid_json__": str(raw)}
            if not isinstance(arguments, dict):
                arguments = {"__invalid_json__": str(raw)}
            calls.append(LLMToolCall(
                id=str(getattr(item, "call_id", None) or getattr(item, "id", "")),
                name=str(getattr(item, "name", "")),
                arguments=arguments,
            ))
        return tuple(calls)
