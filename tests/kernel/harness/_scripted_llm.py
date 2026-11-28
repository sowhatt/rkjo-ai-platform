"""Deterministic LLM double that replays scripted turns."""

from rkjo_kernel.llm.models import LLMResponse, LLMToolCall, LLMUsage


def call(name, call_id=None, **arguments):
    return LLMToolCall(id=call_id or f"call-{name}-{len(arguments)}", name=name, arguments=arguments)


class ScriptedLLM:
    def __init__(self, turns, *, model="scripted-model"):
        self.turns = list(turns)
        self.requests = []
        self.contexts = []
        self.model = model

    def generate(self, request, *, context):
        self.requests.append(request)
        self.contexts.append(context)
        if not self.turns:
            raise AssertionError("ScriptedLLM ran out of turns")
        turn = self.turns.pop(0)
        if callable(turn):
            turn = turn(request)
        if isinstance(turn, Exception):
            raise turn
        if isinstance(turn, str):
            return LLMResponse(content=turn, provider="scripted", model=self.model, usage=LLMUsage(10, 5))
        return LLMResponse(content="", provider="scripted", model=self.model, usage=LLMUsage(10, 5), tool_calls=tuple(turn))
