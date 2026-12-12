"""Thin model-call layer: budget guard, usage metering, provider abstraction (real Anthropic or scripted fake)."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .config import settings
from .store import get_store


class BudgetExceeded(RuntimeError):
    pass


class LLMUnavailable(RuntimeError):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class LLMResult:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    model: str
    usage: dict = field(default_factory=dict)
    cost_sar: float = 0.0
    latency_s: float = 0.0

    def json(self) -> Any:
        t = self.text.strip()
        if t.startswith("```"):
            t = t.strip("`")
            t = t[t.find("{"):]
        start, end = t.find("{"), t.rfind("}")
        return json.loads(t[start:end + 1])


# A fake provider is a coroutine (purpose, model, system, messages, tools) -> LLMResult. Used by offline tests.
FakeProvider = Callable[[str, str, Any, list, list | None], Awaitable[LLMResult]]
_fake: FakeProvider | None = None


def set_fake_provider(fn: FakeProvider | None) -> None:
    global _fake
    _fake = fn


_client = None


def _anthropic():
    global _client
    if _client is None:
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover
            raise LLMUnavailable("anthropic package not installed") from e
        _client = anthropic.AsyncAnthropic(max_retries=2, timeout=120.0)
    return _client


def _fallback_ok(model: str) -> bool:
    return model in ("claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2")


async def complete(
    *,
    run_id: str,
    purpose: str,
    model: str,
    system: str | list,
    messages: list,
    tools: list | None = None,
    output_schema: dict | None = None,
    effort: str | None = None,
    max_tokens: int = 4000,
) -> LLMResult:
    store = get_store()
    spent_total = store.total_spend_sar()
    if spent_total >= settings.budget_sar:
        raise BudgetExceeded(
            f"Experiment budget reached ({spent_total:.2f} of {settings.budget_sar:.2f} SAR estimated). "
            "Raise NAWA_BUDGET_SAR to continue."
        )
    if store.total_spend_sar(run_id) >= settings.per_request_budget_sar:
        raise BudgetExceeded(f"Per-request budget of {settings.per_request_budget_sar:.2f} SAR reached.")

    t0 = time.time()
    if _fake is not None:
        res = await _fake(purpose, model, system, messages, tools)
    else:
        res = await _call_anthropic(model, system, messages, tools, output_schema, effort, max_tokens)
    res.latency_s = time.time() - t0
    u = res.usage
    res.cost_sar = store.record_usage(
        run_id, purpose, res.model or model, u.get("input_tokens", 0), u.get("output_tokens", 0),
        u.get("cache_read", 0), u.get("cache_write", 0),
    )
    return res


async def _call_anthropic(model, system, messages, tools, output_schema, effort, max_tokens) -> LLMResult:
    client = _anthropic()
    kwargs: dict[str, Any] = dict(model=model, max_tokens=max_tokens, messages=messages)
    # Stable prefix (tools + system) is cached; volatile page state lives in messages.
    if isinstance(system, str):
        kwargs["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    else:
        kwargs["system"] = system
    if tools:
        kwargs["tools"] = tools
    oc: dict[str, Any] = {}
    if effort:
        oc["effort"] = effort
    if output_schema:
        oc["format"] = {"type": "json_schema", "schema": output_schema}
    if oc:
        kwargs["output_config"] = oc
    import anthropic

    try:
        if _fallback_ok(model):
            resp = await client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], extra_body={"fallbacks": "default"}, **kwargs
            )
        else:
            resp = await client.messages.create(**kwargs)
    except anthropic.AuthenticationError as e:
        raise LLMUnavailable("Model API authentication failed. Check ANTHROPIC_API_KEY in .env.") from e
    except anthropic.APIConnectionError as e:
        raise LLMUnavailable(f"Cannot reach the model API: {e}") from e

    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    calls = [ToolCall(b.id, b.name, dict(b.input or {})) for b in resp.content if getattr(b, "type", "") == "tool_use"]
    u = resp.usage
    usage = {
        "input_tokens": getattr(u, "input_tokens", 0) or 0,
        "output_tokens": getattr(u, "output_tokens", 0) or 0,
        "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
        "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
    }
    return LLMResult(text=text, tool_calls=calls, stop_reason=resp.stop_reason or "", model=resp.model or model, usage=usage)
