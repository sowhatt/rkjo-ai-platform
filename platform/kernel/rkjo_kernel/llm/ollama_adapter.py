"""Ollama adapter for the RKJO LLM port."""

from __future__ import annotations

import json
from time import perf_counter
from uuid import uuid4
from urllib.parse import quote
from typing import Any

import httpx

from rkjo_kernel.llm.models import (
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMToolCall,
    LLMUsage,
)


class OllamaLLMAdapter:
    """Execute provider-neutral LLM requests through the Ollama HTTP API."""

    provider = "ollama"

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        default_model: str = "qwen3:8b",
        require_usage: bool = False,
        timeout_seconds: float = 60.0,
        client: httpx.Client | None = None,
        think: bool | None = None,
    ) -> None:
        normalized_url = base_url.strip().rstrip("/")

        if not normalized_url:
            raise ValueError("base_url must not be empty.")

        if not default_model.strip():
            raise ValueError("default_model must not be empty.")

        if timeout_seconds <= 0:
            raise ValueError(
                "timeout_seconds must be greater than 0."
            )

        self.think = think
        self.base_url = normalized_url
        self.default_model = default_model.strip()
        self.require_usage = require_usage
        self._owns_client = client is None
        self.client = client or httpx.Client(
            base_url=self.base_url,
            timeout=timeout_seconds,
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

        payload: dict[str, Any] = {
            "model": model,
            "stream": False,
            "messages": [
                self._message(message, request)
                for message in request.messages
            ],
        }

        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in request.tools
            ]

        if request.max_output_tokens is not None:
            payload["options"] = {"num_predict": request.max_output_tokens, "temperature": 0}
        if self.think is not None:
            payload["think"] = self.think
        started = perf_counter()

        response = self.client.post(
            "/api/chat",
            json=payload,
            headers={"X-RKJO-" + key.replace("_", "-"): quote(str(request.metadata[key]), safe="")
                     for key in ("tenant_id", "mission_id", "trace_id") if key in request.metadata},
        )
        response.raise_for_status()

        latency_ms = int(
            (perf_counter() - started) * 1000
        )

        body = response.json()
        message = body.get("message") or {}
        content = str(
            message.get("content") or ""
        ).strip()

        tool_calls = self._tool_calls(message)

        if not content and not tool_calls:
            raise RuntimeError(
                "Ollama returned empty output."
            )

        if self.require_usage and any(type(body.get(k)) is not int or body[k] <= 0
                                      for k in ("prompt_eval_count", "eval_count")):
            raise RuntimeError("Ollama usage is missing or invalid; call remains charged.")
        return LLMResponse(
            content=content,
            provider=self.provider,
            model=str(
                body.get("model") or model
            ),
            usage=LLMUsage(
                input_tokens=self._token_count(
                    body,
                    "prompt_eval_count",
                ),
                output_tokens=self._token_count(
                    body,
                    "eval_count",
                ),
            ),
            latency_ms=latency_ms,
            metadata={
                "trace_id": request.trace_id,
                "tenant_id": request.tenant_id,
                "base_url": self.base_url,
            },
            tool_calls=tool_calls,
        )

    @staticmethod
    def _message(message: LLMMessage, request: LLMRequest) -> dict[str, Any]:
        item: dict[str, Any] = {"role": message.role, "content": message.content}
        if message.tool_calls:
            item["tool_calls"] = [
                {"function": {"name": call.name, "arguments": call.arguments}}
                for call in message.tool_calls
            ]
        if message.role == "tool":
            name = message.name
            if name is None:
                for previous in request.messages:
                    for call in previous.tool_calls:
                        if call.id == message.tool_call_id:
                            name = call.name
            if name:
                item["tool_name"] = name
        return item

    @staticmethod
    def _tool_calls(message: dict[str, Any]) -> tuple[LLMToolCall, ...]:
        calls: list[LLMToolCall] = []
        for index, raw in enumerate(message.get("tool_calls") or ()):
            function = (raw or {}).get("function") or {}
            arguments = function.get("arguments") or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = {"__invalid_json__": arguments}
            if not isinstance(arguments, dict):
                arguments = {"__invalid_json__": str(arguments)}
            name = str(function.get("name") or "").strip()
            if not name:
                continue
            calls.append(LLMToolCall(
                id=str(raw.get("id") or f"call_{index}_{uuid4().hex[:8]}"),
                name=name,
                arguments=arguments,
            ))
        return tuple(calls)

    @staticmethod
    def _token_count(
        body: dict[str, Any],
        field_name: str,
    ) -> int:
        value = body.get(field_name, 0)

        if isinstance(value, bool):
            return 0

        if isinstance(value, int) and value >= 0:
            return value

        return 0
