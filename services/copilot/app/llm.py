"""Model plane.

SREAgent does not have an opinion about which model you run. It has an opinion
about the *contract*: chat with tool-calling, a token budget, a hard timeout,
and a transcript you can audit afterwards.

Anything speaking the OpenAI chat-completions shape works unchanged — vLLM,
SGLang, Ollama, llama.cpp, TGI, LM Studio, NVIDIA NIM, OpenRouter, Together.
Anthropic gets a thin adapter because its tool schema differs.

Running a 30B-class instruct model on two A10Gs is enough for incident triage.
The bottleneck is retrieval quality and tool design, not parameter count.
"""

from __future__ import annotations

import asyncio
import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Mapping
from uuid import uuid4

import httpx

from .settings import LLMSettings


RETRYABLE_STATUS_CODES = {408, 409, 425, 429, 500, 502, 503, 504}


class ProviderError(RuntimeError):
    """A provider error safe to show in logs and the admin console."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Completion:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    stop_reason: str = "stop"


@dataclass
class ProbeResult:
    ok: bool
    provider: str
    base_url: str
    model: str
    model_available: bool | None
    latency_ms: int

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "model_available": self.model_available,
            "latency_ms": self.latency_ms,
        }


class LLM(ABC):
    """Every provider returns the same Completion; the agent never branches."""

    def __init__(
        self,
        settings: LLMSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.settings = settings
        self.model = settings.model
        self.base_url = settings.base_url
        self.api_key = settings.api_key
        timeout = httpx.Timeout(
            settings.request_timeout_s,
            connect=settings.connect_timeout_s,
        )
        self._client = httpx.AsyncClient(
            timeout=timeout,
            verify=settings.verify_tls,
            transport=transport,
            follow_redirects=False,
        )

    @abstractmethod
    async def complete(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float | None = None,
    ) -> Completion: ...

    async def stream(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        """Default: no streaming. The UI falls back to step-level updates,
        which is usually better anyway — engineers want to see which tool ran,
        not tokens arriving."""
        result = await self.complete(messages, tools, temperature)
        yield result.text

    async def probe(self) -> ProbeResult:
        """Verify provider connectivity without exposing credentials."""
        started = time.perf_counter()
        result = await self.complete(
            [{"role": "user", "content": "Reply with OK."}],
            tools=[],
            temperature=0.0,
        )
        return ProbeResult(
            ok=bool(result.text),
            provider=self.settings.provider,
            base_url=self.base_url,
            model=self.model,
            model_available=None,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "SREAgent-Copilot/0.1",
        }

    async def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        for attempt in range(self.settings.max_retries + 1):
            try:
                response = await self._client.request(method, url, **kwargs)
            except httpx.RequestError as exc:
                if attempt < self.settings.max_retries:
                    await asyncio.sleep(self._retry_delay(attempt, None))
                    continue
                raise ProviderError(
                    f"{self.settings.provider} request failed: {type(exc).__name__}"
                ) from exc

            if (
                response.status_code in RETRYABLE_STATUS_CODES
                and attempt < self.settings.max_retries
            ):
                await asyncio.sleep(self._retry_delay(attempt, response))
                continue

            if response.is_error:
                raise self._provider_error(response)
            return response

        raise ProviderError(f"{self.settings.provider} request failed after retries")

    def _retry_delay(
        self, attempt: int, response: httpx.Response | None
    ) -> float:
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    return min(max(float(retry_after), 0.0), 10.0)
                except ValueError:
                    pass
        return min(self.settings.retry_backoff_s * (2**attempt), 10.0)

    def _provider_error(self, response: httpx.Response) -> ProviderError:
        message = ""
        try:
            body = response.json()
            if isinstance(body, dict):
                error = body.get("error", body)
                if isinstance(error, dict):
                    message = str(error.get("message", ""))
                elif isinstance(error, str):
                    message = error
        except ValueError:
            pass

        if self.api_key and message:
            message = message.replace(self.api_key, "[redacted]")
        detail = f": {message[:300]}" if message else ""
        return ProviderError(
            f"{self.settings.provider} returned HTTP {response.status_code}{detail}",
            status_code=response.status_code,
        )


class OpenAICompatible(LLM):
    """Covers roughly every self-hosted server in use today."""

    async def complete(self, messages, tools, temperature=None) -> Completion:
        started = time.perf_counter()
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": (
                self.settings.temperature if temperature is None else temperature
            ),
            "max_tokens": self.settings.max_output_tokens,
        }
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
            payload["tool_choice"] = "auto"

        response = await self._request(
            "POST",
            f"{self.base_url}/chat/completions",
            json=payload,
            headers={
                **self._headers(),
                "Idempotency-Key": str(uuid4()),
            },
        )
        try:
            body = response.json()
            choice = body["choices"][0]
            message = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                f"{self.settings.provider} returned an invalid chat-completions response"
            ) from exc

        calls: list[ToolCall] = []
        try:
            calls = [
                ToolCall(
                    id=tc.get("id", f"call_{i}"),
                    name=tc["function"]["name"],
                    arguments=_loads(tc["function"]["arguments"]),
                )
                for i, tc in enumerate(message.get("tool_calls") or [])
            ]
        except (KeyError, TypeError) as exc:
            raise ProviderError(
                f"{self.settings.provider} returned an invalid tool call"
            ) from exc

        usage = body.get("usage") or {}
        return Completion(
            text=_content_text(message.get("content")),
            tool_calls=calls,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            latency_ms=int((time.perf_counter() - started) * 1000),
            stop_reason=choice.get("finish_reason") or "stop",
        )

    async def probe(self) -> ProbeResult:
        started = time.perf_counter()
        response = await self._request(
            "GET",
            f"{self.base_url}/models",
            headers=self._headers(),
        )
        try:
            body = response.json()
            if not isinstance(body, dict):
                raise TypeError("models response is not an object")
            models = {
                item["id"]
                for item in body.get("data", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            }
        except (ValueError, TypeError) as exc:
            raise ProviderError(
                f"{self.settings.provider} returned an invalid models response"
            ) from exc
        return ProbeResult(
            ok=True,
            provider=self.settings.provider,
            base_url=self.base_url,
            model=self.model,
            model_available=self.model in models if models else None,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


class Anthropic(LLM):
    async def complete(self, messages, tools, temperature=None) -> Completion:
        started = time.perf_counter()
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        turns = [m for m in messages if m["role"] != "system"]

        response = await self._request(
            "POST",
            f"{self.base_url}/v1/messages",
            json={
                "model": self.model,
                "system": system,
                "messages": _to_anthropic(turns),
                "max_tokens": self.settings.max_output_tokens,
                "temperature": (
                    self.settings.temperature if temperature is None else temperature
                ),
                "tools": [
                    {
                        "name": t["name"],
                        "description": t["description"],
                        "input_schema": t["parameters"],
                    }
                    for t in tools
                ],
            },
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )
        try:
            body = response.json()
            text = "".join(b["text"] for b in body["content"] if b["type"] == "text")
            calls = [
                ToolCall(id=b["id"], name=b["name"], arguments=b["input"])
                for b in body["content"]
                if b["type"] == "tool_use"
            ]
            usage = body["usage"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError("anthropic returned an invalid messages response") from exc
        return Completion(
            text=text,
            tool_calls=calls,
            prompt_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            latency_ms=int((time.perf_counter() - started) * 1000),
            stop_reason=body.get("stop_reason") or "stop",
        )


class Ollama(OpenAICompatible):
    """Ollama uses the same ``/v1`` contract with a local placeholder key."""


_PROVIDERS = {
    "openai_compatible": OpenAICompatible,
    "vllm": OpenAICompatible,
    "openai": OpenAICompatible,
    "openrouter": OpenAICompatible,
    "nim": OpenAICompatible,
    "anthropic": Anthropic,
    "ollama": Ollama,
}


def build_llm(
    env: Mapping[str, str] | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LLM:
    settings = LLMSettings.from_env(env)
    provider = settings.provider
    if provider not in _PROVIDERS:
        raise ValueError(
            f"Unknown LLM_PROVIDER '{provider}'. Supported: {', '.join(sorted(_PROVIDERS))}"
        )
    return _PROVIDERS[provider](settings, transport=transport)


def _content_text(content: object) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") in {None, "text"}
        )
    return str(content)


def _loads(raw: object) -> dict:
    """Small models sometimes emit arguments as a JSON string, sometimes as a
    dict, and occasionally with a trailing comma. Be forgiving here so a
    formatting quirk does not abort an investigation."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {"_unparsed": raw}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        cleaned = raw.strip().rstrip(",").replace(",\n}", "\n}")
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            return {"_unparsed": raw}


def _to_anthropic(turns: list[dict]) -> list[dict]:
    out = []
    for turn in turns:
        if turn["role"] == "tool":
            out.append({
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": turn["tool_call_id"],
                    "content": turn["content"],
                }],
            })
        else:
            out.append({"role": turn["role"], "content": turn["content"]})
    return out
