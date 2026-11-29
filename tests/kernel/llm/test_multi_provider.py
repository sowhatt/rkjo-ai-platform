"""Anthropic and Chat Completions adapters, provider factory, replay state."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from rkjo_kernel.harness.conversation import message_from_dict, message_to_dict
from rkjo_kernel.llm.anthropic_adapter import AnthropicLLMAdapter
from rkjo_kernel.llm.chat_completions_adapter import ChatCompletionsLLMAdapter
from rkjo_kernel.llm.models import LLMMessage, LLMRequest, LLMToolCall, LLMToolSpec
from rkjo_kernel.llm.providers import build_llm_adapter, validate_remote_url

TOOL = LLMToolSpec(name="search", description="Search documents",
                   parameters={"type": "object", "properties": {"q": {"type": "string"}}})


class _Block(NS):
    def model_dump(self, mode="python", exclude_none=False):
        return {k: v for k, v in vars(self).items() if not (exclude_none and v is None)}


class FakeAnthropic:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)

    def close(self):
        pass


def _anthropic_response(blocks, stop="end_turn", usage=(120, 30)):
    return NS(content=blocks, stop_reason=stop,
              usage=NS(input_tokens=usage[0], output_tokens=usage[1],
                       cache_read_input_tokens=0, cache_creation_input_tokens=None))


def test_anthropic_tool_loop_replays_raw_blocks():
    first = _anthropic_response([
        _Block(type="thinking", thinking="", signature="sig-1"),
        _Block(type="text", text="Je cherche."),
        _Block(type="tool_use", id="toolu_1", name="search", input={"q": "wifi"}),
    ], stop="tool_use")
    second = _anthropic_response([_Block(type="text", text="Le code est MIMOSA-2026.")])
    fake = FakeAnthropic([first, second])
    adapter = AnthropicLLMAdapter(api_key="k", default_model="claude-opus-5-5", effort="low",
                                  require_usage=True, client=fake)

    messages = [LLMMessage(role="system", content="Réponds en français."),
                LLMMessage(role="user", content="Quel est le code wifi ?")]
    r1 = adapter.generate(LLMRequest(messages=tuple(messages), tools=(TOOL,), max_output_tokens=2048))
    assert r1.tool_calls == (LLMToolCall(id="toolu_1", name="search", arguments={"q": "wifi"}),)
    call = fake.calls[0]
    assert call["system"] == "Réponds en français."
    assert call["max_tokens"] == 2048
    assert call["output_config"] == {"effort": "low"}
    assert call["tools"][0]["input_schema"]["properties"]["q"]["type"] == "string"
    assert "temperature" not in call

    # The harness persists the assistant turn (provider_state survives JSON).
    assistant = message_from_dict(message_to_dict(LLMMessage(
        role="assistant", content=r1.content, tool_calls=r1.tool_calls, provider_state=r1.provider_state)))
    messages += [assistant,
                 LLMMessage(role="tool", content="MIMOSA-2026", tool_call_id="toolu_1", name="search"),
                 LLMMessage(role="tool", content="(rien)", tool_call_id="toolu_2", name="search")]
    r2 = adapter.generate(LLMRequest(messages=tuple(messages), tools=(TOOL,)))
    assert r2.content == "Le code est MIMOSA-2026."
    sent = fake.calls[1]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    # Thinking block replayed unchanged, signature included.
    assert sent[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-1"}
    # Both tool results merged into one user turn.
    assert [b["tool_use_id"] for b in sent[2]["content"]] == ["toolu_1", "toolu_2"]
    assert fake.calls[1]["max_tokens"] == 4096


def test_anthropic_without_state_rebuilds_blocks_and_handles_stops():
    fake = FakeAnthropic([
        _anthropic_response([_Block(type="text", text="ok")]),
        _anthropic_response([], stop="refusal"),
        _anthropic_response([_Block(type="thinking", thinking="", signature="s")], stop="max_tokens"),
    ])
    adapter = AnthropicLLMAdapter(api_key="k", client=fake)
    history = (LLMMessage(role="user", content="a"),
               LLMMessage(role="assistant", content="", tool_calls=(LLMToolCall(id="c1", name="search"),)),
               LLMMessage(role="tool", content="r", tool_call_id="c1"))
    adapter.generate(LLMRequest(messages=history))
    assert fake.calls[0]["messages"][1]["content"] == [
        {"type": "tool_use", "id": "c1", "name": "search", "input": {}}]
    with pytest.raises(RuntimeError, match="refusal"):
        adapter.generate(LLMRequest(messages=history[:1]))
    with pytest.raises(RuntimeError, match="RKJO_LLM_MAX_OUTPUT_TOKENS"):
        adapter.generate(LLMRequest(messages=history[:1]))


def test_anthropic_state_from_another_model_is_not_replayed():
    fake = FakeAnthropic([_anthropic_response([_Block(type="text", text="ok")])])
    adapter = AnthropicLLMAdapter(api_key="k", default_model="claude-sonnet-5-5", client=fake)
    state = {"provider": "anthropic", "model": "claude-opus-5-5",
             "content": [{"type": "text", "text": "old"}]}
    adapter.generate(LLMRequest(messages=(
        LLMMessage(role="user", content="a"),
        LLMMessage(role="assistant", content="visible", provider_state=state),
        LLMMessage(role="user", content="b"))))
    assert fake.calls[0]["messages"][1]["content"] == [{"type": "text", "text": "visible"}]


class FakeChat:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.chat = NS(completions=self)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)

    def close(self):
        pass


def _chat_response(content=None, tool_calls=None, usage=(50, 10), finish="stop"):
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls), finish_reason=finish)],
              usage=NS(prompt_tokens=usage[0], completion_tokens=usage[1]))


def test_chat_completions_tool_loop():
    fake = FakeChat([
        _chat_response(tool_calls=[NS(id=None, function=NS(name="search", arguments='{"q":"wifi"}'))]),
        _chat_response(content=[{"type": "text", "text": "MIMOSA-2026"}]),
    ])
    adapter = ChatCompletionsLLMAdapter(provider="Mistral", base_url="https://api.mistral.ai/v1/",
                                        api_key="k", default_model="mistral-small-latest",
                                        require_usage=True, client=fake)
    r1 = adapter.generate(LLMRequest(messages=(LLMMessage(role="system", content="sys"),
                                               LLMMessage(role="user", content="wifi ?")),
                                     tools=(TOOL,), max_output_tokens=256))
    assert r1.provider == "mistral"
    assert r1.tool_calls[0].name == "search" and r1.tool_calls[0].id.startswith("call_")
    assert fake.calls[0]["tools"][0]["function"]["name"] == "search"
    assert fake.calls[0]["max_tokens"] == 256
    r2 = adapter.generate(LLMRequest(messages=(
        LLMMessage(role="user", content="wifi ?"),
        LLMMessage(role="assistant", content="", tool_calls=r1.tool_calls),
        LLMMessage(role="tool", content="MIMOSA-2026", tool_call_id=r1.tool_calls[0].id))))
    assert r2.content == "MIMOSA-2026"
    sent = fake.calls[1]["messages"]
    assert sent[1]["content"] is None
    assert sent[1]["tool_calls"][0]["function"]["arguments"] == '{"q": "wifi"}'
    assert sent[2] == {"role": "tool", "tool_call_id": r1.tool_calls[0].id, "content": "MIMOSA-2026"}


def test_chat_completions_missing_usage_is_refused():
    fake = FakeChat([NS(choices=[NS(message=NS(content="x", tool_calls=None), finish_reason="stop")], usage=None)])
    adapter = ChatCompletionsLLMAdapter(provider="groq", base_url="https://x", api_key="k",
                                        default_model="m", require_usage=True, client=fake)
    with pytest.raises(RuntimeError, match="usage"):
        adapter.generate(LLMRequest(messages=(LLMMessage(role="user", content="a"),)))


@pytest.fixture
def clean_env(monkeypatch):
    for name in ("RKJO_LLM_API_KEY", "RKJO_LLM_BASE_URL", "RKJO_LLM_EFFORT", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                 "MISTRAL_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.mark.parametrize("provider,key_env,url", [
    ("mistral", "MISTRAL_API_KEY", "https://api.mistral.ai/v1"),
    ("gemini", "GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai"),
    ("groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1"),
    ("openrouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
    ("deepseek", "DEEPSEEK_API_KEY", "https://api.deepseek.com/v1"),
])
def test_presets(clean_env, provider, key_env, url):
    with pytest.raises(RuntimeError, match=key_env):
        build_llm_adapter(provider, model="m", timeout_seconds=5)
    clean_env.setenv(key_env, "secret")
    adapter = build_llm_adapter(provider, model="m", timeout_seconds=5)
    assert isinstance(adapter, ChatCompletionsLLMAdapter)
    assert adapter.provider == provider and adapter.base_url == url
    adapter.close()


def test_anthropic_openai_and_compatible_factory(clean_env):
    clean_env.setenv("ANTHROPIC_API_KEY", "secret")
    clean_env.setenv("RKJO_LLM_EFFORT", "LOW")
    adapter = build_llm_adapter("anthropic", model="claude-opus-5-5", timeout_seconds=5)
    assert isinstance(adapter, AnthropicLLMAdapter) and adapter.effort == "low"
    adapter.close()
    with pytest.raises(RuntimeError, match="RKJO_LLM_BASE_URL"):
        build_llm_adapter("compatible", model="m", timeout_seconds=5)
    clean_env.setenv("RKJO_LLM_BASE_URL", "http://vllm.railway.internal:8000/v1")
    adapter = build_llm_adapter("compatible", model="m", timeout_seconds=5)  # no key needed
    assert adapter.provider == "compatible"
    adapter.close()
    clean_env.setenv("RKJO_LLM_API_KEY", "override")
    adapter = build_llm_adapter("openai", model="gpt", timeout_seconds=5)
    assert adapter.provider == "openai"
    adapter.close()
    with pytest.raises(ValueError, match="must be one of"):
        build_llm_adapter("cohere", model="m", timeout_seconds=5)


@pytest.mark.parametrize("url", ["http://api.example.com/v1", "https://user:pw@api.example.com", "https://x/?a=1"])
def test_remote_url_rules(url):
    with pytest.raises(ValueError):
        validate_remote_url(url)


def test_provider_state_only_on_assistant():
    with pytest.raises(ValueError):
        LLMMessage(role="user", content="a", provider_state={"x": 1})
