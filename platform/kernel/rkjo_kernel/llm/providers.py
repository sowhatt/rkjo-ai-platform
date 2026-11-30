"""Build the configured LLM adapter from the environment.

``RKJO_LLM_PROVIDER`` picks the adapter:

- ``openai``: OpenAI Responses API (``OPENAI_API_KEY``).
- ``anthropic``: Claude Messages API (``ANTHROPIC_API_KEY``).
- ``mistral``, ``gemini``, ``groq``, ``openrouter``, ``deepseek``: Chat
  Completions compatible presets with their own key variable.
- ``compatible``: any other Chat Completions endpoint
  (``RKJO_LLM_BASE_URL`` required).
- ``ollama``: local model on a loopback address only.

``RKJO_LLM_API_KEY`` overrides the provider's own key variable and
``RKJO_LLM_BASE_URL`` overrides a preset's URL (e.g. an EU endpoint or a
proxy). Remote URLs must be HTTPS; plain HTTP is accepted only for loopback
and private ``*.internal`` hosts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class ChatCompletionsPreset:
    base_url: str
    key_env: str


CHAT_COMPLETIONS_PRESETS: dict[str, ChatCompletionsPreset] = {
    "mistral": ChatCompletionsPreset("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "gemini": ChatCompletionsPreset("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "groq": ChatCompletionsPreset("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ChatCompletionsPreset("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "deepseek": ChatCompletionsPreset("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"),
}

SUPPORTED_PROVIDERS = ("openai", "anthropic", *CHAT_COMPLETIONS_PRESETS, "compatible", "ollama")
LOCAL_PROVIDERS = frozenset({"ollama"})


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def _key(provider_env: str, *, required: bool = True) -> str:
    key = _env("RKJO_LLM_API_KEY") or _env(provider_env)
    if required and not key:
        raise RuntimeError(f"{provider_env} (or RKJO_LLM_API_KEY) is required for this LLM provider.")
    return key


def validate_remote_url(url: str) -> str:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not host:
        raise ValueError("RKJO_LLM_BASE_URL must be a plain http(s) URL without credentials or query.")
    private = host in {"127.0.0.1", "localhost", "::1"} or host.endswith(".internal")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and private):
        raise ValueError("RKJO_LLM_BASE_URL must use HTTPS (HTTP only for loopback or *.internal hosts).")
    return url.strip().rstrip("/")


def build_llm_adapter(provider: str, *, model: str, timeout_seconds: int):
    """Return the adapter for ``provider``. Raises on unknown or misconfigured ones."""

    provider = provider.strip().lower()
    if provider == "openai":
        from rkjo_kernel.llm.openai_adapter import OpenAILLMAdapter

        return OpenAILLMAdapter(api_key=_key("OPENAI_API_KEY"), default_model=model,
                                timeout_seconds=timeout_seconds, max_retries=0, require_usage=True)

    if provider == "anthropic":
        from rkjo_kernel.llm.anthropic_adapter import AnthropicLLMAdapter

        base_url = _env("RKJO_LLM_BASE_URL")
        return AnthropicLLMAdapter(
            api_key=_key("ANTHROPIC_API_KEY"), default_model=model,
            effort=_env("RKJO_LLM_EFFORT").lower() or None,
            timeout_seconds=timeout_seconds, max_retries=0, require_usage=True,
            base_url=validate_remote_url(base_url) if base_url else None,
        )

    if provider in CHAT_COMPLETIONS_PRESETS or provider == "compatible":
        from rkjo_kernel.llm.chat_completions_adapter import ChatCompletionsLLMAdapter

        preset = CHAT_COMPLETIONS_PRESETS.get(provider)
        base_url = _env("RKJO_LLM_BASE_URL") or (preset.base_url if preset else "")
        if not base_url:
            raise RuntimeError("RKJO_LLM_BASE_URL is required when RKJO_LLM_PROVIDER=compatible.")
        headers = {}
        if provider == "openrouter":
            headers["X-Title"] = "RKJO"
        return ChatCompletionsLLMAdapter(
            provider=provider,
            base_url=validate_remote_url(base_url),
            api_key=_key(preset.key_env if preset else "RKJO_LLM_API_KEY", required=preset is not None),
            default_model=model,
            require_usage=True,
            timeout_seconds=timeout_seconds,
            max_retries=0,
            default_headers=headers,
        )

    if provider == "ollama":
        from rkjo_kernel.llm.ollama_adapter import OllamaLLMAdapter

        url = os.getenv("RKJO_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        parsed = urlparse(url)
        # An arbitrary Ollama URL must never masquerade as a local model.
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username or parsed.password or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment):
            raise ValueError("Local Ollama requires an explicit loopback HTTP endpoint.")
        return OllamaLLMAdapter(base_url=url, default_model=model, timeout_seconds=timeout_seconds,
                                think=False, require_usage=True)

    raise ValueError("RKJO_LLM_PROVIDER must be one of: " + ", ".join(SUPPORTED_PROVIDERS) + ".")
