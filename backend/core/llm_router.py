"""LLM generation with provider fallback behind one circuit breaker per provider.

Every structured generation in the app (answers, Verifier, lead scoring, document
classification, conflict judging, customer summaries) goes through `generate_json`. It
tries the providers named in `LLM_PROVIDER_ORDER` (default: OpenAI -> Gemini -> DeepSeek)
and moves on to the next one when a provider is failing or its API key is rejected.

Why a breaker and not just "try the next one on error": on the live chat path a provider
that is down costs a full request timeout *per call*. Once a provider has failed
`LLM_BREAKER_FAILURE_THRESHOLD` times in a row its breaker opens and the provider is
skipped outright, so a dead provider adds no latency until it is probed again.

    CLOSED     calls go through; consecutive failures are counted.
    OPEN       the provider is skipped until its cooldown ends.
    HALF_OPEN  cooldown over: exactly one call is let through as a probe. Success closes
               the breaker, failure reopens it.

What counts as a failure:
    AUTH       401/403 or an "API key not valid" 400. Opens the breaker immediately with the
               long auth cooldown, because a rejected key does not heal by waiting.
    TRANSIENT  timeouts, connection errors, 429, 5xx. Counted towards the threshold.
    REQUEST    other 4xx. A bug in this one request (for example a schema the provider
               cannot compile), not a sign the provider is unhealthy: fall through to the
               next provider without touching the breaker.
    BAD_OUTPUT the provider answered, but not with parseable JSON for the schema. Same
               treatment as REQUEST.

Embeddings are not routed here: they stay on Gemini because a different embedding model
would produce vectors that are not comparable with the ones already stored in Qdrant.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, TypeVar

import httpx
from google.genai import errors as genai_errors
from pydantic import BaseModel

from backend.core import gemini_client, tracing
from backend.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)

DEFAULT_PROVIDER_ORDER = ("openai", "gemini", "deepseek")


# --------------------------------------------------------------------------------------
# Errors and failure classification
# --------------------------------------------------------------------------------------


class LLMError(RuntimeError):
    """Base class for routing failures."""


class LLMNotConfiguredError(LLMError):
    """No provider has an API key, so there is nothing to call."""


class LLMUnavailableError(LLMError):
    """Every provider that could be tried failed, or all of them are circuit-open."""


class ProviderHTTPError(RuntimeError):
    """An OpenAI-compatible provider answered with an HTTP error status.

    Carries the status explicitly so classification never has to parse a message, and
    never carries request headers, so an API key cannot leak through it.
    """

    def __init__(self, provider: str, status_code: int, message: str):
        super().__init__(f"{provider} returned HTTP {status_code}: {message}")
        self.provider = provider
        self.status_code = status_code


class FailureKind(StrEnum):
    AUTH = "auth"
    TRANSIENT = "transient"
    REQUEST = "request"
    BAD_OUTPUT = "bad_output"


_BAD_KEY_MARKERS = ("api key not valid", "api_key_invalid", "incorrect api key", "invalid api key")


def _classify_status(status_code: int, message: str) -> FailureKind:
    if status_code in (401, 403):
        return FailureKind.AUTH
    if status_code in (408, 429) or status_code >= 500:
        return FailureKind.TRANSIENT
    # Gemini reports a bad key as HTTP 400 INVALID_ARGUMENT rather than 401.
    if any(marker in message.lower() for marker in _BAD_KEY_MARKERS):
        return FailureKind.AUTH
    return FailureKind.REQUEST


def classify_failure(exc: BaseException) -> FailureKind:
    """Decide how a provider exception affects its breaker."""
    if isinstance(exc, ProviderHTTPError):
        return _classify_status(exc.status_code, str(exc))
    if isinstance(exc, genai_errors.APIError):
        return _classify_status(int(getattr(exc, "code", 0) or 0), str(exc))
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError, ConnectionError, TimeoutError)):
        return FailureKind.TRANSIENT
    # pydantic.ValidationError and json errors are both ValueErrors.
    if isinstance(exc, ValueError):
        return FailureKind.BAD_OUTPUT
    # Unknown: assume the provider call itself failed rather than silently trusting it.
    return FailureKind.TRANSIENT


def _status_of(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return status if isinstance(status, int) else None


# --------------------------------------------------------------------------------------
# Circuit breaker
# --------------------------------------------------------------------------------------


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


def _now() -> float:
    # A named wrapper so tests can move time without patching the global `time` module.
    return time.monotonic()


class CircuitBreaker:
    """Thread-safe breaker for one provider. State is per process, which is deliberate:
    each worker learns about an outage from its own traffic, with no shared store to fail."""

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int,
        recovery_seconds: float,
        auth_cooldown_seconds: float,
        clock: Callable[[], float] | None = None,
    ):
        self.name = name
        self._failure_threshold = failure_threshold
        self._recovery_seconds = recovery_seconds
        self._auth_cooldown_seconds = auth_cooldown_seconds
        self._clock = clock or _now
        self._lock = threading.Lock()
        self._state = BreakerState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._cooldown = recovery_seconds
        self._open_reason: FailureKind | None = None
        self._probe_started_at: float | None = None

    @property
    def state(self) -> BreakerState:
        with self._lock:
            return self._state

    def allow_request(self) -> bool:
        """Whether a call may go to the provider now. Marks the single half-open probe."""
        with self._lock:
            now = self._clock()
            if self._state is BreakerState.CLOSED:
                return True
            if self._state is BreakerState.OPEN:
                if now - self._opened_at < self._cooldown:
                    return False
                self._state = BreakerState.HALF_OPEN
                self._probe_started_at = now
                logger.info(
                    "LLM circuit half-open; sending one probe call.",
                    extra={"event": "llm.circuit.half_open", "provider": self.name},
                )
                return True
            # HALF_OPEN: one probe at a time. A probe that never reported back (a crashed
            # worker thread) must not wedge the breaker, so it expires after one cooldown.
            if self._probe_started_at is not None and now - self._probe_started_at < self._cooldown:
                return False
            self._probe_started_at = now
            return True

    def allow_forced(self) -> bool:
        """Last-resort attempt when every provider is skipped.

        Failing without calling anything is a guaranteed failure, so a provider that is
        only waiting out a transient cooldown is tried anyway. A rejected key is not: it
        would fail again and just hammer the provider with bad credentials."""
        with self._lock:
            return self._open_reason is not FailureKind.AUTH or self._state is BreakerState.CLOSED

    def record_success(self) -> None:
        with self._lock:
            if self._state is not BreakerState.CLOSED:
                logger.info(
                    "LLM circuit closed; provider is answering again.",
                    extra={"event": "llm.circuit.closed", "provider": self.name},
                )
            self._state = BreakerState.CLOSED
            self._failures = 0
            self._open_reason = None
            self._probe_started_at = None

    def record_failure(self, kind: FailureKind) -> None:
        with self._lock:
            now = self._clock()
            if kind is FailureKind.AUTH:
                self._open(now, self._auth_cooldown_seconds, kind)
                return
            if self._state is not BreakerState.CLOSED:
                # A failed probe, or a forced attempt while open: back to a full cooldown.
                self._open(now, self._recovery_seconds, kind)
                return
            self._failures += 1
            if self._failures >= self._failure_threshold:
                self._open(now, self._recovery_seconds, kind)

    def _open(self, now: float, cooldown: float, reason: FailureKind) -> None:
        was_open = self._state is BreakerState.OPEN
        self._state = BreakerState.OPEN
        self._opened_at = now
        self._cooldown = cooldown
        self._open_reason = reason
        self._probe_started_at = None
        if not was_open:
            logger.warning(
                "LLM circuit opened; provider is skipped until the cooldown ends.",
                extra={
                    "event": "llm.circuit.opened",
                    "provider": self.name,
                    "reason": reason.value,
                    "cooldown_seconds": cooldown,
                    "consecutive_failures": self._failures,
                },
            )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            remaining = 0.0
            if self._state is BreakerState.OPEN:
                remaining = max(self._cooldown - (self._clock() - self._opened_at), 0.0)
            return {
                "provider": self.name,
                "state": self._state.value,
                "consecutive_failures": self._failures,
                "open_reason": self._open_reason.value if self._open_reason else None,
                "retry_in_seconds": round(remaining, 1),
            }


_breakers: dict[str, CircuitBreaker] = {}
_breakers_lock = threading.Lock()


def get_breaker(name: str) -> CircuitBreaker:
    with _breakers_lock:
        breaker = _breakers.get(name)
        if breaker is None:
            settings = get_settings()
            breaker = CircuitBreaker(
                name,
                failure_threshold=settings.llm_breaker_failure_threshold,
                recovery_seconds=settings.llm_breaker_recovery_seconds,
                auth_cooldown_seconds=settings.llm_breaker_auth_cooldown_seconds,
            )
            _breakers[name] = breaker
        return breaker


def reset_breakers() -> None:
    """Forget every breaker (tests, and after changing the thresholds)."""
    with _breakers_lock:
        _breakers.clear()


def breaker_status() -> list[dict[str, Any]]:
    """Current state of every configured provider's breaker, in fallback order."""
    return [get_breaker(name).snapshot() for name in configured_providers(get_settings())]


def _provider_model(provider: str, settings: Settings) -> str:
    """The model a provider would be asked for, as shown to users."""
    if provider == "openai":
        return settings.openai_model
    if provider == "deepseek":
        return settings.deepseek_model
    return settings.gemini_model_accurate


def llm_status() -> dict[str, Any]:
    """Whether text generation can currently work, and which provider/model would serve it.

    Reads breaker state only - it never calls a provider, so it is free to poll. A provider
    counts as usable unless its breaker is OPEN; a key that has never been tried (or is
    wrong but has not failed yet) therefore shows as usable until the first request proves
    otherwise. `active` is the first usable provider in fallback order, i.e. the one the
    next request will try first.
    """
    settings = get_settings()
    providers: list[dict[str, Any]] = []
    for name in configured_providers(settings):
        snapshot = get_breaker(name).snapshot()
        providers.append(
            {
                "provider": name,
                "model": _provider_model(name, settings),
                "state": snapshot["state"],
                "available": snapshot["state"] != BreakerState.OPEN.value,
            }
        )
    active = next((item for item in providers if item["available"]), None)
    return {
        "available": active is not None,
        "active": {"provider": active["provider"], "model": active["model"]} if active else None,
        "providers": providers,
    }


def llm_available() -> bool:
    """True when at least one configured provider is not circuit-open."""
    return bool(llm_status()["available"])


# --------------------------------------------------------------------------------------
# Providers
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Request:
    prompt: str
    schema: type[BaseModel]
    system_instruction: str | None
    temperature: float | None
    model: str | None
    low_latency: bool
    timeout_seconds: float | None


_http: httpx.Client | None = None
_http_lock = threading.Lock()


def _http_client() -> httpx.Client:
    global _http
    with _http_lock:
        if _http is None:
            _http = httpx.Client()
        return _http


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])[:300]
        if isinstance(error, str):
            return error[:300]
    except ValueError:
        pass
    return (response.text or response.reason_phrase or "")[:300]


def _record_usage(provider: str, model: str, usage: dict[str, Any] | None) -> None:
    if not usage:
        return
    input_tokens = int(usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("completion_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or input_tokens + output_tokens)
    usage_id = uuid.uuid4().hex
    tracing.step(
        "llm.usage",
        usage_id=usage_id,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
    )
    if not get_settings().observability_metrics_enabled:
        return
    try:
        from backend.core.observability_sink import persist_llm_usage

        persist_llm_usage(
            usage_id=usage_id,
            run_id=tracing.current_run_id(),
            operation=f"{provider}_generation",
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )
    except Exception:  # pragma: no cover - metrics must never break generation
        logger.warning(
            "Could not record %s token usage.",
            provider,
            exc_info=True,
            extra={"event": "observability.usage.record.failed"},
        )


def _openai_compatible_json(
    *,
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    request: _Request,
    native_json_schema: bool,
    default_timeout_seconds: float,
) -> BaseModel | None:
    """One chat-completions call constrained to `request.schema`.

    OpenAI enforces a JSON Schema (`json_schema`). DeepSeek only offers `json_object`, which
    guarantees valid JSON but not its shape, so the schema is spelled out in the prompt there.
    Both are validated with the Pydantic model afterwards, as the Gemini path does.
    """
    schema_dict = gemini_client._serving_safe_schema(request.schema)
    system = request.system_instruction or ""

    body: dict[str, Any] = {"model": model, "stream": False}
    if request.temperature is not None:
        body["temperature"] = request.temperature
    if native_json_schema:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": request.schema.__name__, "schema": schema_dict},
        }
    else:
        body["response_format"] = {"type": "json_object"}
        system = (
            f"{system}\n\nRespond with a single JSON object that matches this JSON Schema, "
            f"and nothing else:\n{json.dumps(schema_dict, ensure_ascii=False)}"
        ).strip()

    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": request.prompt})
    body["messages"] = messages

    response = _http_client().post(
        f"{base_url.rstrip('/')}/chat/completions",
        json=body,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=request.timeout_seconds or default_timeout_seconds,
    )
    if response.status_code >= 400:
        raise ProviderHTTPError(provider, response.status_code, _error_message(response))

    data = response.json()
    _record_usage(provider, model, data.get("usage"))

    choices = data.get("choices") or []
    content = (choices[0].get("message") or {}).get("content") if choices else None
    if not content or not content.strip():
        return None
    return request.schema.model_validate_json(content)


def _call_openai(settings: Settings, request: _Request) -> BaseModel | None:
    return _openai_compatible_json(
        provider="openai",
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        model=settings.openai_model,
        request=request,
        native_json_schema=True,
        default_timeout_seconds=settings.gemini_request_timeout_seconds,
    )


def _call_deepseek(settings: Settings, request: _Request) -> BaseModel | None:
    return _openai_compatible_json(
        provider="deepseek",
        base_url=settings.deepseek_base_url,
        api_key=settings.deepseek_api_key,
        model=settings.deepseek_model,
        request=request,
        native_json_schema=False,
        default_timeout_seconds=settings.gemini_request_timeout_seconds,
    )


def _call_gemini(settings: Settings, request: _Request) -> BaseModel | None:
    return gemini_client.generate_json(
        request.prompt,
        request.schema,
        request.system_instruction,
        temperature=request.temperature,
        model=request.model,
        low_latency=request.low_latency,
        timeout_seconds=request.timeout_seconds,
    )


_PROVIDERS: dict[str, tuple[Callable[[Settings], str], Callable[[Settings, _Request], BaseModel | None]]] = {
    "openai": (lambda s: s.openai_api_key, _call_openai),
    "gemini": (lambda s: s.GEMINI_API_KEY, _call_gemini),
    "deepseek": (lambda s: s.deepseek_api_key, _call_deepseek),
}


def configured_providers(settings: Settings) -> list[str]:
    """Providers that have an API key, in the configured fallback order."""
    names: list[str] = []
    for raw in settings.llm_provider_order.split(","):
        name = raw.strip().lower()
        if not name or name in names:
            continue
        if name not in _PROVIDERS:
            logger.warning(
                "Ignoring unknown LLM provider in LLM_PROVIDER_ORDER.",
                extra={"event": "llm.provider.unknown", "provider": name},
            )
            continue
        names.append(name)
    return [name for name in names if _PROVIDERS[name][0](settings).strip()]


# --------------------------------------------------------------------------------------
# Routing
# --------------------------------------------------------------------------------------


@dataclass
class _Outcome:
    provider: str
    result: BaseModel | None = None
    exc: Exception | None = None
    kind: FailureKind | None = None
    empty: bool = False


def _attempt(name: str, settings: Settings, request: _Request) -> _Outcome:
    breaker = get_breaker(name)
    started = time.perf_counter()
    try:
        result = _PROVIDERS[name][1](settings, request)
    except Exception as exc:
        kind = classify_failure(exc)
        if kind in (FailureKind.AUTH, FailureKind.TRANSIENT):
            breaker.record_failure(kind)
        else:
            # The provider answered; this one request was the problem, not its health.
            breaker.record_success()
        logger.warning(
            "LLM provider call failed.",
            extra={
                "event": "llm.provider.failed",
                "provider": name,
                "kind": kind.value,
                "status_code": _status_of(exc),
                "error_type": type(exc).__name__,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )
        return _Outcome(name, exc=exc, kind=kind)

    breaker.record_success()
    if result is None:
        logger.warning(
            "LLM provider returned nothing parseable.",
            extra={"event": "llm.provider.empty", "provider": name},
        )
        return _Outcome(name, empty=True)
    return _Outcome(name, result=result)


def generate_json(
    prompt: str,
    schema: type[ModelT],
    system_instruction: str | None = None,
    *,
    temperature: float | None = None,
    model: str | None = None,
    low_latency: bool = False,
    timeout_seconds: float | None = None,
) -> ModelT | None:
    """`gemini_client.generate_json` with provider fallback; same signature and contract.

    `model` and `low_latency` are Gemini concepts: the other providers use their own
    configured model. Returns None only when a provider answered but nothing parsed, which
    is what callers already treat as "no judgement"; if every provider failed instead, an
    exception is raised.
    """
    settings = get_settings()
    names = configured_providers(settings)
    if not names:
        raise LLMNotConfiguredError(
            "No LLM provider is configured: set OPENAI_API_KEY, GEMINI_API_KEY or DEEPSEEK_API_KEY."
        )

    request = _Request(prompt, schema, system_instruction, temperature, model, low_latency, timeout_seconds)
    outcomes: list[_Outcome] = []
    skipped: list[str] = []

    def served(outcome: _Outcome) -> ModelT:
        failed = [o.provider for o in outcomes]
        if failed:
            logger.warning(
                "LLM request served by a fallback provider.",
                extra={"event": "llm.fallback.used", "served_by": outcome.provider, "failed": failed},
            )
            tracing.step("llm.fallback", served_by=outcome.provider, failed=failed)
        return outcome.result  # type: ignore[return-value]

    for name in names:
        if not get_breaker(name).allow_request():
            skipped.append(name)
            continue
        outcome = _attempt(name, settings, request)
        if outcome.result is not None:
            return served(outcome)
        outcomes.append(outcome)

    if not outcomes:
        # Every provider is circuit-open. Refusing to call anything guarantees a failure,
        # so try the ones that are only waiting out a transient cooldown.
        for name in skipped:
            if not get_breaker(name).allow_forced():
                continue
            outcome = _attempt(name, settings, request)
            if outcome.result is not None:
                return served(outcome)
            outcomes.append(outcome)

    if any(o.empty for o in outcomes):
        return None

    errors = [o for o in outcomes if o.exc is not None]
    if len(errors) == 1 and len(outcomes) == 1:
        # One provider tried and failed: surface its own error, unwrapped, so callers that
        # inspect it (Gemini quota detection) behave exactly as before the router existed.
        raise errors[0].exc  # type: ignore[misc]

    if not errors:
        detail = ", ".join(skipped) or "none"
        raise LLMUnavailableError(f"Every LLM provider is circuit-open or rejected the key (skipped: {detail}).")

    summary = "; ".join(f"{o.provider}={o.kind.value if o.kind else 'error'}" for o in errors)
    # Chain from the Gemini error when there is one: `is_gemini_quota_error` walks __cause__
    # to tell an Admin the quota ran out rather than reporting a generic outage.
    cause = next((o.exc for o in errors if o.provider == "gemini"), errors[-1].exc)
    raise LLMUnavailableError(f"All LLM providers failed ({summary}).") from cause
