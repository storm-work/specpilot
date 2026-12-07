"""Chat model: OpenAI-compatible Chat Completions over plain HTTP (Groq by default).

One protocol, an ordered model list (IfcDelta ADR 0004): on 429/5xx/timeout the next model
is tried, also in the middle of an agent run. Groq's free tier limits are per model, so the
fallback model has its own budget.
"""

import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

Message = dict[str, Any]
# Groq 400s for model output it could not parse (bad tool call or bad text)
_GENERATION_FAILED = re.compile(r"tool_use_failed|output_parse_failed")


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
    # e.g. {"type": "json_object"} for the eval judge
    response_format: dict | None = None
    # When every model is rate-limited: wait up to this many seconds (Retry-After) and try again,
    # at most `max_waits` times. 0 for the API (answer 503 at once); evals set it to finish runs.
    max_wait: float = 0.0
    max_waits: int = 5
    client: httpx.Client | None = None
    sleep: Callable[[float], None] = time.sleep
    _skip: set[str] = field(default_factory=set, repr=False)  # models that failed in this run

    def complete(
        self, messages: Sequence[Message], tools: Sequence[dict] | None = None, *, max_tokens: int
    ) -> ChatReply:
        for attempt in range(self.max_waits + 1):
            try:
                return self._complete_once(messages, tools, max_tokens)
            except ProvidersBusyError as e:
                wait = e.retry_after if e.retry_after is not None else 20.0
                if attempt == self.max_waits or not self.max_wait or wait > self.max_wait:
                    raise
                self.sleep(wait + 1.0)
                self._skip.clear()
        raise ChatError("unreachable")  # pragma: no cover

    def _complete_once(
        self, messages: Sequence[Message], tools: Sequence[dict] | None, max_tokens: int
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
                if self.reasoning_effort and ("gpt-oss" in model or "qwen3" in model):
                    body["reasoning_effort"] = self.reasoning_effort
                if self.response_format:
                    body["response_format"] = self.response_format
                try:
                    r = self._post(client, body)
                    if r.status_code == 400 and _GENERATION_FAILED.search(r.text):
                        r = self._post(client, body)  # a sampling glitch: one retry, same model
                except httpx.TransportError as e:
                    errors.append(f"{model}: {type(e).__name__}")
                    self._skip.add(model)
                    continue
                if r.status_code == 429 or r.status_code >= 500:
                    # keep the reason: "tokens per day" means wait hours, not seconds
                    errors.append(f"{model}: {r.status_code} {_limit_reason(r.text)}")
                    retry_after = _seconds(r.headers.get("retry-after")) or retry_after
                    self._skip.add(model)
                    continue
                if r.status_code >= 400:
                    # Bad key, bad request, or the model produced output Groq could not parse
                    # (400 `tool_use_failed` / `output_parse_failed`, already retried once):
                    # another model may well get it right.
                    if r.status_code == 400 and (m := _GENERATION_FAILED.search(r.text)):
                        errors.append(f"{model}: {m.group(0)}")
                        continue
                    raise ChatError(f"{model} {r.status_code}: {r.text[:300]}")
                return _parse(r.json(), model)
        finally:
            if self.client is None:
                client.close()
        raise ProvidersBusyError("all models busy: " + "; ".join(errors), retry_after)

    def _post(self, client: httpx.Client, body: dict[str, Any]) -> httpx.Response:
        return client.post(
            f"{self.base_url}/chat/completions",
            json=body,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )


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


def _limit_reason(body: str) -> str:
    """Groq's 429 text names the limit ("tokens per minute (TPM)" / "per day (TPD)") and the
    wait; keep that part, drop the organisation id."""
    m = re.search(r"on (\w+ per \w+ \(\w+\)).*?(Please try again in [\w.]+)", body, re.S)
    return f"{m.group(1)}; {m.group(2)}" if m else body[:160]
