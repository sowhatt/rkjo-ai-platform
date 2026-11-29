"""JSON-safe conversation (de)serialization for durable harness state."""

from __future__ import annotations

from typing import Any

from rkjo_kernel.llm.models import LLMMessage, LLMToolCall


def message_to_dict(message: LLMMessage) -> dict[str, Any]:
    item: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        item["tool_calls"] = [
            {"id": call.id, "name": call.name, "arguments": call.arguments}
            for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        item["tool_call_id"] = message.tool_call_id
    if message.name is not None:
        item["name"] = message.name
    if message.provider_state is not None:
        item["provider_state"] = message.provider_state
    return item


def message_from_dict(item: dict[str, Any]) -> LLMMessage:
    return LLMMessage(
        role=str(item["role"]),
        content=str(item.get("content") or ""),
        tool_calls=tuple(
            LLMToolCall(
                id=str(call["id"]),
                name=str(call["name"]),
                arguments=dict(call.get("arguments") or {}),
            )
            for call in item.get("tool_calls") or ()
        ),
        tool_call_id=item.get("tool_call_id"),
        name=item.get("name"),
        provider_state=item.get("provider_state"),
    )


def messages_to_dicts(messages: list[LLMMessage] | tuple[LLMMessage, ...]) -> list[dict[str, Any]]:
    return [message_to_dict(message) for message in messages]


def messages_from_dicts(items: list[dict[str, Any]]) -> list[LLMMessage]:
    return [message_from_dict(item) for item in items]


def estimate_tokens(messages: list[LLMMessage] | tuple[LLMMessage, ...]) -> int:
    """Cheap provider-agnostic estimate (~4 chars per token + overhead)."""
    total = 0
    for message in messages:
        size = len(message.content)
        for call in message.tool_calls:
            size += len(call.name) + len(str(call.arguments))
        total += size // 4 + 4
    return total
