import json
from types import SimpleNamespace

import pytest

from rkjo_kernel.llm.gateway import LLMGateway
from rkjo_kernel.llm.models import LLMMessage, LLMRequest, LLMResponse, LLMToolCall, LLMToolSpec
from rkjo_kernel.llm.ollama_adapter import OllamaLLMAdapter
from rkjo_kernel.llm.openai_adapter import OpenAILLMAdapter
from rkjo_kernel.llm.registry import LLMProviderRegistry
from rkjo_kernel.llm.router import LLMRouter
from rkjo_kernel.mission.execution_context import ExecutionContext

WEATHER = LLMToolSpec(
    name="get_weather",
    description="Weather for a city.",
    parameters={"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
)


def conversation():
    return (
        LLMMessage(role="system", content="Be useful."),
        LLMMessage(role="user", content="Weather in Paris?"),
        LLMMessage(role="assistant", tool_calls=(LLMToolCall(id="call_1", name="get_weather", arguments={"city": "Paris"}),)),
        LLMMessage(role="tool", content='{"temperature": 21}', tool_call_id="call_1"),
    )


def test_models_validate_tool_messages():
    with pytest.raises(ValueError):
        LLMMessage(role="tool", content="x")
    with pytest.raises(ValueError):
        LLMMessage(role="user", tool_calls=(LLMToolCall(id="a", name="b"),))
    with pytest.raises(ValueError):
        LLMResponse(content="", provider="p", model="m")
    assert LLMResponse(content="", provider="p", model="m", tool_calls=(LLMToolCall(id="a", name="b"),)).tool_calls
    with pytest.raises(ValueError):
        LLMRequest(messages=conversation(), tools=(WEATHER, WEATHER))


class FakeResponses:
    def __init__(self, response):
        self.response = response
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def test_openai_adapter_sends_function_tools_and_parses_calls():
    response = SimpleNamespace(
        output_text="",
        output=[
            SimpleNamespace(type="reasoning"),
            SimpleNamespace(type="function_call", call_id="call_2", name="get_weather", arguments='{"city": "Lyon"}'),
        ],
        usage=SimpleNamespace(input_tokens=20, output_tokens=8),
    )
    client = SimpleNamespace(responses=FakeResponses(response))
    adapter = OpenAILLMAdapter(api_key="k", default_model="m", client=client)

    result = adapter.generate(LLMRequest(messages=conversation(), tools=(WEATHER,)))

    kwargs = client.responses.kwargs
    assert kwargs["instructions"] == "Be useful."
    assert kwargs["tools"] == [{"type": "function", "name": "get_weather", "description": "Weather for a city.", "parameters": WEATHER.parameters}]
    assert kwargs["input"] == [
        {"role": "user", "content": "Weather in Paris?"},
        {"type": "function_call", "call_id": "call_1", "name": "get_weather", "arguments": json.dumps({"city": "Paris"})},
        {"type": "function_call_output", "call_id": "call_1", "output": '{"temperature": 21}'},
    ]
    assert result.content == ""
    assert result.tool_calls == (LLMToolCall(id="call_2", name="get_weather", arguments={"city": "Lyon"}),)


def test_openai_adapter_keeps_plain_text_path_without_tools():
    response = SimpleNamespace(output_text="Hi", output=[], usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    client = SimpleNamespace(responses=FakeResponses(response))
    OpenAILLMAdapter(api_key="k", client=client).generate(LLMRequest(messages=(LLMMessage(role="user", content="Hello"),)))
    assert client.responses.kwargs["input"] == "USER:\nHello"
    assert "tools" not in client.responses.kwargs


def test_openai_adapter_tolerates_invalid_json_arguments():
    response = SimpleNamespace(
        output_text="",
        output=[SimpleNamespace(type="function_call", call_id="c", name="get_weather", arguments="{oops")],
        usage=None,
    )
    client = SimpleNamespace(responses=FakeResponses(response))
    result = OpenAILLMAdapter(api_key="k", client=client).generate(LLMRequest(messages=conversation(), tools=(WEATHER,)))
    assert result.tool_calls[0].arguments == {"__invalid_json__": "{oops"}


class FakeOllama:
    def __init__(self, body):
        self.body = body
        self.payload = None

    def post(self, path, *, json, headers):
        self.payload = json
        body = self.body
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)


def test_ollama_adapter_sends_tools_and_parses_calls():
    client = FakeOllama({
        "model": "qwen3:8b",
        "message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "get_weather", "arguments": {"city": "Nice"}}}]},
        "prompt_eval_count": 30,
        "eval_count": 9,
    })
    adapter = OllamaLLMAdapter(client=client)

    result = adapter.generate(LLMRequest(messages=conversation(), tools=(WEATHER,)))

    assert client.payload["tools"][0] == {"type": "function", "function": {"name": "get_weather", "description": "Weather for a city.", "parameters": WEATHER.parameters}}
    assert client.payload["messages"][2] == {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "get_weather", "arguments": {"city": "Paris"}}}]}
    assert client.payload["messages"][3] == {"role": "tool", "content": '{"temperature": 21}', "tool_name": "get_weather"}
    assert result.tool_calls[0].name == "get_weather"
    assert result.tool_calls[0].arguments == {"city": "Nice"}
    assert result.tool_calls[0].id


def test_gateway_and_router_preserve_tool_calls():
    class Provider:
        def generate(self, request):
            assert request.tools == (WEATHER,)
            return LLMResponse(content="", provider="p", model="m", tool_calls=(LLMToolCall(id="x", name="get_weather", arguments={"city": "Brest"}),))

    registry = LLMProviderRegistry()
    registry.register("p", Provider())
    gateway = LLMGateway(router=LLMRouter(registry=registry, default_provider="p"))
    result = gateway.generate(
        LLMRequest(messages=conversation(), tools=(WEATHER,)),
        context=ExecutionContext(mission_id="m", tenant_id="t"),
    )
    assert result.tool_calls[0].arguments == {"city": "Brest"}
    assert result.metadata["routed_provider"] == "p"
