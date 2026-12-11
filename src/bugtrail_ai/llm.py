"""Provider-agnostic, API-based LLM client for BugTrail AI."""

from __future__ import annotations

import json
import os
import socket
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class LLMError(RuntimeError):
    """Base class for configured LLM failures."""


class LLMConfigurationError(LLMError):
    """Raised when required provider configuration is missing."""


class LLMAuthenticationError(LLMError):
    """Raised for provider authentication failures."""


class LLMRateLimitError(LLMError):
    """Raised when the provider rate-limits the request."""


class LLMNetworkError(LLMError):
    """Raised for network and transport failures."""


class LLMTimeoutError(LLMError):
    """Raised when the provider request times out."""


class LLMResponseError(LLMError):
    """Raised when the provider response is malformed."""


class LLMClient(Protocol):
    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Return the model's text response."""


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    api_key: str
    base_url: str
    timeout_seconds: float

    @classmethod
    def from_env(cls) -> "LLMConfig":
        provider = os.getenv("BUGTRAIL_LLM_PROVIDER", "groq").strip().lower()
        model = os.getenv("BUGTRAIL_LLM_MODEL", "openai/gpt-oss-120b")
        api_key_name = "GROQ_API_KEY" if provider == "groq" else "BUGTRAIL_LLM_API_KEY"
        api_key = os.getenv(api_key_name, "")
        base_url = os.getenv("BUGTRAIL_LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
        timeout_text = os.getenv("BUGTRAIL_LLM_TIMEOUT_SECONDS", "60")
        if not model:
            raise LLMConfigurationError("BUGTRAIL_LLM_MODEL is not configured")
        if not api_key:
            raise LLMConfigurationError(f"{api_key_name} is not configured")
        try:
            timeout_seconds = float(timeout_text)
        except ValueError as exc:
            raise LLMConfigurationError("BUGTRAIL_LLM_TIMEOUT_SECONDS must be numeric") from exc
        if timeout_seconds <= 0:
            raise LLMConfigurationError("BUGTRAIL_LLM_TIMEOUT_SECONDS must be greater than zero")
        return cls(provider, model, api_key, base_url, timeout_seconds)


class OpenAICompatibleClient:
    """Minimal standard-library client for OpenAI-compatible chat APIs."""

    def __init__(self, config: LLMConfig) -> None:
        if config.provider not in {"groq", "openai", "openai_compatible"}:
            raise LLMConfigurationError(f"Unsupported LLM provider: {config.provider}")
        self.config = config

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        payload = {
            "model": self.config.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        request = Request(
            f"{self.config.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.config.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise LLMAuthenticationError("LLM authentication failed") from exc
            if exc.code == 429:
                raise LLMRateLimitError("LLM provider rate limit reached") from exc
            raise LLMNetworkError(f"LLM provider returned HTTP {exc.code}") from exc
        except (TimeoutError, socket.timeout) as exc:
            raise LLMTimeoutError("LLM request timed out") from exc
        except URLError as exc:
            raise LLMNetworkError("LLM network request failed") from exc
        try:
            response_data: Any = json.loads(raw)
            content = response_data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise LLMResponseError("LLM response did not contain chat completion content") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMResponseError("LLM response content was empty")
        return content


def create_llm_client_from_env() -> LLMClient:
    """Build the configured client without exposing credentials."""
    return OpenAICompatibleClient(LLMConfig.from_env())

