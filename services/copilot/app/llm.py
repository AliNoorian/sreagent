"""Model plane.

SREAgent does not have an opinion about which model you run. It has an opinion
about the *contract*: chat with tool-calling, a token budget, a hard timeout,
and a transcript you can audit afterwards.

Anything speaking the OpenAI chat-completions shape works unchanged — vLLM,
SGLang, Ollama, llama.cpp, TGI, LM Studio, NVIDIA NIM, OpenRouter, Together.
Anthropic and Bedrock get thin adapters because their tool schema differs.

Running a 30B-class instruct model on two A10Gs is enough for incident triage.
The bottleneck is retrieval quality and tool design, not parameter count.
"""

from __future__ import annotations

import json
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx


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


class LLM(ABC):
    """Every provider returns the same Completion; the agent never branches."""

    def __init__(self, model: str, base_url: str, api_key: str, timeout: float = 120.0):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._client = httpx.AsyncClient(timeout=timeout)

    @abstractmethod
    async def complete(
        self, messages: list[dict], tools: list[dict], temperature: float = 0.1
    ) -> Completion: ...

    async def stream(
        self, messages: list[dict], tools: list[dict], temperature: float = 0.1
    ) -> AsyncIterator[str]:
        """Default: no streaming. The UI falls back to step-level updates,
        which is usually better anyway — engineers want to see which tool ran,
        not tokens arriving."""
        result = await self.complete(messages, tools, temperature)
        yield result.text

    async def aclose(self) -> None:
        await self._client.aclose()


class OpenAICompatible(LLM):
    """Covers roughly every self-hosted server in use today."""

    async def complete(self, messages, tools, temperature=0.1) -> Completion:
        started = time.perf_counter()
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
            payload["tool_choice"] = "auto"

        response = await self._client.post(
            f"{self.base_url}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        response.raise_for_status()
        body = response.json()
        choice = body["choices"][0]
        message = choice["message"]

        calls = [
            ToolCall(
                id=tc.get("id", f"call_{i}"),
                name=tc["function"]["name"],
                arguments=_loads(tc["function"]["arguments"]),
            )
            for i, tc in enumerate(message.get("tool_calls") or [])
        ]
        usage = body.get("usage", {})
        return Completion(
            text=message.get("content") or "",
            tool_calls=calls,
            prompt_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            latency_ms=int((time.perf_counter() - started) * 1000),
            stop_reason=choice.get("finish_reason", "stop"),
        )


class Anthropic(LLM):
    async def complete(self, messages, tools, temperature=0.1) -> Completion:
        started = time.perf_counter()
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        turns = [m for m in messages if m["role"] != "system"]

        response = await self._client.post(
            f"{self.base_url}/v1/messages",
            json={
                "model": self.model,
                "system": system,
                "messages": _to_anthropic(turns),
                "max_tokens": 4096,
                "temperature": temperature,
                "tools": [
                    {
                        "name": t["name"],
                        "description": t["description"],
                        "input_schema": t["parameters"],
                    }
                    for t in tools
                ],
            },
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
        )
        response.raise_for_status()
        body = response.json()

        text = "".join(b["text"] for b in body["content"] if b["type"] == "text")
        calls = [
            ToolCall(id=b["id"], name=b["name"], arguments=b["input"])
            for b in body["content"]
            if b["type"] == "tool_use"
        ]
        return Completion(
            text=text,
            tool_calls=calls,
            prompt_tokens=body["usage"]["input_tokens"],
            output_tokens=body["usage"]["output_tokens"],
            latency_ms=int((time.perf_counter() - started) * 1000),
            stop_reason=body.get("stop_reason", "stop"),
        )


class Ollama(OpenAICompatible):
    """Ollama exposes /v1 already; this exists so `LLM_PROVIDER=ollama` reads
    naturally in config and so we can default the base URL."""

    def __init__(self, model: str, base_url: str = "http://localhost:11434/v1", **kw):
        super().__init__(model, base_url, api_key="ollama", **kw)


_PROVIDERS = {
    "openai_compatible": OpenAICompatible,
    "vllm": OpenAICompatible,
    "openai": OpenAICompatible,
    "openrouter": OpenAICompatible,
    "nim": OpenAICompatible,
    "anthropic": Anthropic,
    "ollama": Ollama,
}


def build_llm() -> LLM:
    provider = os.environ.get("LLM_PROVIDER", "openai_compatible")
    if provider not in _PROVIDERS:
        raise ValueError(
            f"Unknown LLM_PROVIDER '{provider}'. Supported: {', '.join(sorted(_PROVIDERS))}"
        )
    return _PROVIDERS[provider](
        model=os.environ["LLM_MODEL"],
        base_url=os.environ.get("LLM_BASE_URL", "http://localhost:8000/v1"),
        api_key=os.environ.get("LLM_API_KEY", "not-needed"),
        timeout=float(os.environ.get("LLM_REQUEST_TIMEOUT_S", 120)),
    )


def _loads(raw: str | dict) -> dict:
    """Small models sometimes emit arguments as a JSON string, sometimes as a
    dict, and occasionally with a trailing comma. Be forgiving here so a
    formatting quirk does not abort an investigation."""
    if isinstance(raw, dict):
        return raw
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
