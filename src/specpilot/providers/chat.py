"""Chat model: OpenAI-compatible Chat Completions over plain HTTP (Groq by default).

One protocol, an ordered model list (IfcDelta ADR 0004): on 429/5xx/timeout the next model
is tried, also in the middle of an agent run. Groq's free tier limits are per model, so the
fallback model has its own budget.
"""

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

Message = dict[str, Any]


class ChatError(RuntimeError):
    pass


class ProvidersBusyError(ChatError):
    """Every model in the list is rate-limited or failing: tell the user to retry later."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(slots=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text from the model; parsed and validated by the tool layer


@dataclass(slots=True)
class ChatReply:
    content: str
    tool_calls: list[ToolCall]
    model: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str | None

    def as_message(self) -> Message:
        """The assistant turn to append to the conversation."""
        msg: Message = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": c.arguments},
                }
                for c in self.tool_calls
            ]
        return msg


class ChatModel(Protocol):
    def complete(
        self, messages: Sequence[Message], tools: Sequence[dict] | None = None, *, max_tokens: int
    ) -> ChatReply: ...


@dataclass
class OpenAICompatChat:
    """`POST {base_url}/chat/completions` with tools. Works with Groq, OpenAI, Gemini's
    OpenAI endpoint. No SDK: the request is small and this keeps the fallback logic visible."""

    api_key: str
    models: list[str]
    base_url: str = "https://api.groq.com/openai/v1"
    timeout: float = 60.0
    # gpt-oss models think before answering; "low" keeps tokens (and the free-tier budget) down.
    reasoning_effort: str | None = "low"
    temperature: float = 0.1
    client: httpx.Client | None = None
    sleep: Callable[[float], None] = time.sleep
    _skip: set[str] = field(default_factory=set, repr=False)  # models that failed in this run

    def complete(
        self, messages: Sequence[Message], tools: Sequence[dict] | None = None, *, max_tokens: int
    ) -> ChatReply:
        client = self.client or httpx.Client(timeout=self.timeout)
        errors: list[str] = []
        retry_after: float | None = None
        try:
            for model in [m for m in self.models if m not in self._skip] or self.models:
                body: dict[str, Any] = {
                    "model": model,
                    "messages": list(messages),
                    "max_tokens": max_tokens,
                    "temperature": self.temperature,
                }
                if tools:
                    body["tools"] = list(tools)
                    body["tool_choice"] = "auto"
                if self.reasoning_effort and "gpt-oss" in model:
                    body["reasoning_effort"] = self.reasoning_effort
                try:
                    r = client.post(
                        f"{self.base_url}/chat/completions",
                        json=body,
                        headers={"Authorization": f"Bearer {self.api_key}"},
                    )
                except httpx.TransportError as e:
                    errors.append(f"{model}: {type(e).__name__}")
                    self._skip.add(model)
                    continue
                if r.status_code == 429 or r.status_code >= 500:
                    errors.append(f"{model}: {r.status_code}")
                    retry_after = _seconds(r.headers.get("retry-after")) or retry_after
                    self._skip.add(model)
                    continue
                if r.status_code >= 400:
                    # Bad key, bad request, or the model produced an invalid tool call
                    # (Groq answers 400 `tool_use_failed`): not fixed by another model's quota,
                    # but a different model may well get the tool call right.
                    if r.status_code == 400 and "tool_use_failed" in r.text:
                        errors.append(f"{model}: tool_use_failed")
                        continue
                    raise ChatError(f"{model} {r.status_code}: {r.text[:300]}")
                return _parse(r.json(), model)
        finally:
            if self.client is None:
                client.close()
        raise ProvidersBusyError("all models busy: " + "; ".join(errors), retry_after)


def _seconds(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


def _parse(data: dict, model: str) -> ChatReply:
    choice = data["choices"][0]
    msg = choice.get("message") or {}
    calls = [
        ToolCall(
            c.get("id") or f"call_{i}",
            c["function"]["name"],
            c["function"].get("arguments") or "{}",
        )
        for i, c in enumerate(msg.get("tool_calls") or [])
    ]
    usage = data.get("usage") or {}
    return ChatReply(
        content=msg.get("content") or "",
        tool_calls=calls,
        model=data.get("model") or model,
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        finish_reason=choice.get("finish_reason"),
    )


@dataclass
class ScriptedChat:
    """Test double: returns prepared replies in order and records what it was sent."""

    replies: list[ChatReply]
    calls: list[list[Message]] = field(default_factory=list)

    def complete(
        self, messages: Sequence[Message], tools: Sequence[dict] | None = None, *, max_tokens: int
    ) -> ChatReply:
        self.calls.append(json.loads(json.dumps(list(messages))))
        if not self.replies:
            raise ChatError("ScriptedChat ran out of replies")
        return self.replies.pop(0)


def make_chat() -> ChatModel:
    from specpilot.config import get_settings

    s = get_settings()
    if s.llm_api_key is None:
        raise RuntimeError("LLM_API_KEY (or GROQ_API_KEY) is not set (see .env.example)")
    return OpenAICompatChat(
        api_key=s.llm_api_key.get_secret_value(),
        models=list(s.llm_models),
        base_url=s.llm_base_url,
        reasoning_effort=s.llm_reasoning_effort,
    )
