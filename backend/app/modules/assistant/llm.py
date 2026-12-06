"""LLM providers for the reply assistant (P7-T4, D-05): none, Ollama or OpenAI-compatible.

Standard library HTTP (``urllib``) run in a worker thread: no extra dependency. Every failure
(connection refused, timeout, HTTP error, malformed answer) becomes ``LlmUnavailableError``, so the
assistant falls back to passages only (FR-6.7). The ticket text goes to the configured endpoint
only; with ``none`` nothing leaves the system.
"""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

import anyio

from app.core.config import Settings

TEMPERATURE = 0.2
MAX_TOKENS = 400
SEED = 42  # Ollama: the same prompt gives the same draft


class LlmUnavailableError(Exception):
    """The model could not produce an answer (off, unreachable, timed out or malformed)."""


class Llm(Protocol):
    model: str

    async def generate(self, prompt: str) -> str: ...


@dataclass
class NoLlm:
    model: str = "none"

    async def generate(self, prompt: str) -> str:
        raise LlmUnavailableError("no LLM provider is configured")


def _post_json(url: str, body: dict[str, Any], headers: dict[str, str], timeout: float) -> Any:
    if not url.startswith(("http://", "https://")):
        raise LlmUnavailableError("the LLM URL must be http or https")
    request = urllib.request.Request(  # noqa: S310 (scheme checked above)
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise LlmUnavailableError(type(error).__name__) from None


@dataclass
class Ollama:
    base_url: str
    model: str
    timeout: float

    async def generate(self, prompt: str) -> str:
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": {"temperature": TEMPERATURE, "num_predict": MAX_TOKENS, "seed": SEED},
        }
        url = self.base_url.rstrip("/") + "/api/chat"
        answer = await anyio.to_thread.run_sync(_post_json, url, body, {}, self.timeout)
        try:
            return str(answer["message"]["content"]).strip()
        except (KeyError, TypeError):
            raise LlmUnavailableError("unexpected answer from Ollama") from None


@dataclass
class OpenAICompatible:
    base_url: str
    model: str
    timeout: float
    api_key: str | None

    async def generate(self, prompt: str) -> str:
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": TEMPERATURE,
            "max_tokens": MAX_TOKENS,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        url = self.base_url.rstrip("/") + "/v1/chat/completions"
        answer = await anyio.to_thread.run_sync(_post_json, url, body, headers, self.timeout)
        try:
            return str(answer["choices"][0]["message"]["content"]).strip()
        except (KeyError, IndexError, TypeError):
            raise LlmUnavailableError("unexpected answer from the LLM endpoint") from None


def from_settings(settings: Settings) -> Llm:
    if settings.llm_provider == "ollama":
        return Ollama(settings.llm_base_url, settings.llm_model, settings.llm_timeout_seconds)
    if settings.llm_provider == "openai_compatible":
        key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else None
        return OpenAICompatible(
            settings.llm_base_url, settings.llm_model, settings.llm_timeout_seconds, key
        )
    return NoLlm()
