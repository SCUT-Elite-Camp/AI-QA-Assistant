"""Job-local completion budgets and bounded, permission-aware model transport."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import RLock
from typing import Callable
import logging
import json
import math
import os
import re
import time
from typing import Iterator
from urllib.parse import urlsplit

import requests

from agent.config.settings import settings
from .access import check_research_model_access

logger = logging.getLogger(__name__)


class ResearchTokenBudgetExceeded(RuntimeError):
    pass


class ResearchWindowCompletionExceeded(ResearchTokenBudgetExceeded):
    def __init__(self, remaining: int):
        super().__init__("research_cost_window_exceeded")
        self.remaining = remaining


@dataclass
class CompletionBudget:
    limit: int
    spent: int = 0
    reserve_hook: Callable[[int], str] | None = None
    settle_hook: Callable[[str, int], None] | None = None
    request_reserve_hook: Callable[[int, int], str] | None = None
    request_settle_hook: Callable[[str, int, int | None], None] | None = None
    lock: RLock = field(default_factory=RLock, repr=False)

    def reserve(self, tokens: int, input_tokens: int = 0) -> str | None:
        with self.lock:
            if tokens + _HEADROOM.get() > self.limit - self.spent:
                raise ResearchTokenBudgetExceeded("research_completion_budget_exceeded")
            reservation = (self.request_reserve_hook(tokens, input_tokens) if self.request_reserve_hook
                           else self.reserve_hook(tokens) if self.reserve_hook else None)
            self.spent += tokens
            return reservation

    def settle(self, reservation: str | None, cap: int, used: int, input_tokens: int | None = None) -> None:
        with self.lock:
            if self.request_settle_hook and reservation:
                self.request_settle_hook(reservation, used, input_tokens)
            elif self.settle_hook and reservation:
                self.settle_hook(reservation, used)
            self.spent += used - cap


_BUDGET: ContextVar[CompletionBudget | None] = ContextVar("research_completion_budget", default=None)
_HEADROOM: ContextVar[int] = ContextVar("research_completion_headroom", default=0)
_WINDOW_HEADROOM: ContextVar[int] = ContextVar("research_window_headroom", default=0)


def shared_window_headroom() -> int:
    return _WINDOW_HEADROOM.get()


@contextmanager
def shared_window_headroom_scope(tokens: int):
    token = _WINDOW_HEADROOM.set(tokens)
    try:
        yield
    finally:
        _WINDOW_HEADROOM.reset(token)


def completion_budget_status() -> dict | None:
    budget = _BUDGET.get()
    if budget is None:
        return None
    with budget.lock:
        return {"limit": budget.limit, "remaining": max(0, budget.limit - budget.spent)}


@contextmanager
def completion_headroom_scope(tokens: int):
    """Keep shared tokens for later roles, including across concurrent reservations."""
    token = _HEADROOM.set(max(tokens, _HEADROOM.get()))
    try:
        yield
    finally:
        _HEADROOM.reset(token)


@contextmanager
def completion_budget_scope(limit: int | None = None, *, spent: int = 0, reserve_hook=None, settle_hook=None,
                            request_reserve_hook=None, request_settle_hook=None) -> Iterator[CompletionBudget]:
    # A renderer may be nested in the approved runtime budget; never reset it.
    current = _BUDGET.get()
    if current is not None:
        yield current
        return
    budget = CompletionBudget(min(limit or settings.RESEARCH_MODEL_TOTAL_TOKENS,
                                  settings.RESEARCH_MODEL_TOTAL_TOKENS), spent, reserve_hook, settle_hook,
                                  request_reserve_hook, request_settle_hook)
    token = _BUDGET.set(budget)
    try:
        yield budget
    finally:
        _BUDGET.reset(token)


def with_bailian_kimi_options(payload: dict, *, model: str, api_base: str, effort: str) -> dict:
    host = urlsplit(api_base).hostname or ""
    if model.casefold() != "kimi-k3.1-pro" or not (
        host.endswith(".maas.aliyuncs.com") or host == "dashscope.aliyuncs.com"
        or host.startswith("dashscope-") and host.endswith(".aliyuncs.com")
    ):
        return payload
    result = dict(payload)
    for key in ("temperature", "top_p", "presence_penalty", "thinking_budget", "thinking"):
        result.pop(key, None)
    result.setdefault("enable_thinking", settings.LLM_THINKING_MODE != "disabled")
    if result["enable_thinking"]:
        result.setdefault("reasoning_effort", effort)
    else:
        result.pop("reasoning_effort", None)
    return result


def with_completion_budget(payload: dict, *, model: str, reasoning_tokens: int | None = None) -> dict:
    """Reserve reasoning in addition to visible output; the provider cap covers both."""
    result = dict(payload)
    if str(result.get("model", model)).casefold().startswith("kimi-k3"):
        result.pop("temperature", None)
    result["messages"] = [dict(m) for m in payload.get("messages", [])]
    output = min(int(result.pop("max_completion_tokens", result.get("max_tokens", 2048))),
                 settings.RESEARCH_MODEL_OUTPUT_TOKENS)
    thinking = result.get("enable_thinking")
    if thinking is None:
        thinking = (result.get("thinking") or {}).get("type", settings.LLM_THINKING_MODE) == "enabled"
    reserve = settings.RESEARCH_MODEL_REASONING_TOKENS if reasoning_tokens is None else min(
        max(0, reasoning_tokens), settings.RESEARCH_REVIEW_REASONING_TOKENS)
    reasoning = reserve if thinking or model.startswith("openai/gpt-oss-") else 0
    result["max_tokens"] = output + reasoning
    instruction = (f"Completion budget: {output + reasoning} tokens including reasoning and final output. "
                   f"Plan for about {reasoning} reasoning tokens and {output} final-output tokens. "
                   "The split is flexible: use reasoning to check support, counterevidence and coverage. "
                   "As the combined cap approaches, summarize verified results and uncertainties into the required output; "
                   "avoid restarting analysis or omitting the final output. Do not mention the budget in the answer.")
    if result["messages"] and result["messages"][0].get("role") == "system":
        result["messages"][0]["content"] = str(result["messages"][0].get("content", "")) + "\n" + instruction
    else:
        result["messages"].insert(0, {"role": "system", "content": instruction})
    return result


def _retry_delay(response) -> float | None:
    value = getattr(response, "headers", {}).get("Retry-After")
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        match = re.search(r"try again in\s+(\d+(?:\.\d+)?)s", str(getattr(response, "text", "")), re.I)
        seconds = float(match.group(1)) if match else 1.0
    if not math.isfinite(seconds) or seconds < 0 or seconds > settings.RESEARCH_MODEL_MAX_RETRY_WAIT_SECONDS:
        return None
    return min(seconds + 0.25, settings.RESEARCH_MODEL_MAX_RETRY_WAIT_SECONDS)


def post_completion(api_base: str, api_key: str, payload: dict, timeout: float) -> dict:
    """Two attempts at most. Reserve failed/unknown usage; reconcile successful usage."""
    payload = dict(payload)
    finalizing = payload.pop("_research_finalize", False) is True
    resize_for_window = payload.pop("_research_resize_for_window", False) is True
    window_retry_cap = payload.pop("_research_window_retry_cap", None)
    minimum = payload.pop("_research_min_completion", 128)
    with completion_budget_scope() as budget, requests.Session() as session:
        proxy = os.getenv("LLM_HTTP_PROXY") or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
        if proxy:
            session.proxies.update({"http": proxy, "https": proxy})
        cap_key = "max_completion_tokens" if "max_completion_tokens" in payload else "max_tokens"
        requested_cap = int(payload.get(cap_key, 2048))
        for attempt in range(2):
            check_research_model_access()
            with budget.lock:
                cap = min(requested_cap, budget.limit - budget.spent - _HEADROOM.get()) if finalizing else requested_cap
                from .metering import stage_remaining
                stage_tokens = stage_remaining()
                if stage_tokens is not None:
                    cap = min(cap, stage_tokens)
                if cap < (minimum if finalizing else 1):
                    raise ResearchTokenBudgetExceeded("research_completion_budget_exceeded")
                # UTF-8 bytes plus framing is a conservative admission estimate,
                # not provider tokenization. Actual prompt usage reconciles it.
                input_estimate = len(json.dumps(payload.get("messages", []), ensure_ascii=False).encode("utf-8")) + 1024
                try:
                    reservation = budget.reserve(cap, input_estimate)
                except ResearchWindowCompletionExceeded as exc:
                    if not resize_for_window or not minimum <= exc.remaining < cap:
                        raise
                    # Admission was rejected before sending or charging. SQLite
                    # rechecks every limit when reserving the smaller request.
                    cap = min(exc.remaining, window_retry_cap) if window_retry_cap else exc.remaining
                    reservation = budget.reserve(cap, input_estimate)
            request_payload = {**payload, cap_key: cap}
            if cap < requested_cap:
                request_payload["messages"] = [*payload.get("messages", []), {"role": "system", "content":
                    f"This request has {cap} completion tokens including reasoning. This overrides earlier token targets. "
                    "Keep reasoning brief and return the smallest complete response allowed by the current contract. "
                    "Keep all required evidence and do not add unsupported facts."}]
            logger.info("Research model request model=%s completion_cap=%d budget_remaining=%d attempt=%d",
                        payload.get("model"), cap, budget.limit - budget.spent, attempt + 1)
            try:
                from data_persistence.admission import admitted_post
                response = admitted_post(session.post, api_base.rstrip("/") + "/chat/completions", json=request_payload,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    timeout=timeout)
            except requests.HTTPError as exc:
                _log_rejection(exc.response, api_key)
                raise
            except requests.RequestException:
                # A timeout may already have been billed. Do not replay an
                # ambiguous request automatically; keep its full reservation.
                raise
            if getattr(response, "status_code", 200) == 413:
                budget.settle(reservation, cap, 0, 0)
            if getattr(response, "status_code", 200) == 429:
                # Rejected requests have no completion. Keep other unknown failures reserved.
                budget.settle(reservation, cap, 0, 0)
                delay = _retry_delay(response)
                if attempt == 0 and delay is not None:
                    logger.warning("Research model rate limited; waiting %.2fs before one retry", delay)
                    check_research_model_access()
                    time.sleep(delay)
                    continue
            try:
                response.raise_for_status()
            except requests.HTTPError:
                _log_rejection(response, api_key)
                raise
            result = response.json()
            usage = result.get("usage") or {}
            used = usage.get("completion_tokens")
            if type(used) is int and used >= 0:
                prompt_used = usage.get("prompt_tokens")
                budget.settle(reservation, cap, used, prompt_used if type(prompt_used) is int and prompt_used >= 0 else None)
                from .metering import current_meter
                meter = current_meter()
                if reservation and meter:
                    meter['repository'].record_reasoning_usage(reservation,
                        (usage.get('completion_tokens_details') or {}).get('reasoning_tokens'))
                if budget.spent > budget.limit:
                    raise ResearchTokenBudgetExceeded("research_completion_budget_exceeded")
            choice = next(iter(result.get("choices", [])), {})
            logger.info("Research model response model=%s completion_tokens=%s reasoning_tokens=%s finish_reason=%s budget_spent=%d",
                        payload.get("model"), used, (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                        choice.get("finish_reason"), budget.spent)
            check_research_model_access()
            return result
        raise RuntimeError("research_model_transport_exhausted")


def _log_rejection(response, api_key: str) -> None:
    if response is None:
        return
    try:
        body = response.json()
        if isinstance(body, list):
            body = next((item for item in body if isinstance(item, dict)), {})
        error = body.get("error", {}) if isinstance(body, dict) else {}
        if not isinstance(error, dict):
            error = {}
        message = str(error.get("message", ""))
        if api_key:
            message = message.replace(api_key, "[redacted]")
        logger.warning("Research model HTTP %s (%s): %s", response.status_code, error.get("code"), message[:300])
    except (ValueError, TypeError):
        pass
