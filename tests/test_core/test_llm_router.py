"""Provider fallback and circuit breaker for LLM generation (backend/core/llm_router.py).

No network and no keys: OpenAI/DeepSeek go through `httpx.MockTransport`, Gemini through a
stub of `gemini_client.generate_json`. Time is moved by patching `llm_router._now`.
"""

import json

import httpx
import pytest
from google.genai import errors as genai_errors
from pydantic import BaseModel

from backend.core import gemini_client, llm_router
from backend.core.config import settings
from backend.core.llm_router import (
    BreakerState,
    CircuitBreaker,
    FailureKind,
    LLMNotConfiguredError,
    LLMUnavailableError,
)


class Answer(BaseModel):
    text: str


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _gemini_error(code: int, message: str = "boom") -> genai_errors.APIError:
    error = genai_errors.APIError.__new__(genai_errors.APIError)
    error.code = code
    error.details = None
    error.message = message
    error.status = None
    error.args = (message,)
    return error


# --------------------------------------------------------------------------------------
# CircuitBreaker
# --------------------------------------------------------------------------------------


def _breaker(clock: _Clock, **overrides) -> CircuitBreaker:
    params = {"failure_threshold": 3, "recovery_seconds": 30.0, "auth_cooldown_seconds": 600.0}
    params.update(overrides)
    return CircuitBreaker("p", clock=clock, **params)


def test_breaker_stays_closed_below_the_threshold_and_a_success_resets_the_count():
    breaker = _breaker(_Clock())

    breaker.record_failure(FailureKind.TRANSIENT)
    breaker.record_failure(FailureKind.TRANSIENT)
    breaker.record_success()
    breaker.record_failure(FailureKind.TRANSIENT)
    breaker.record_failure(FailureKind.TRANSIENT)

    assert breaker.state is BreakerState.CLOSED
    assert breaker.allow_request()


def test_breaker_opens_after_consecutive_failures_and_skips_calls():
    breaker = _breaker(_Clock())

    for _ in range(3):
        breaker.record_failure(FailureKind.TRANSIENT)

    assert breaker.state is BreakerState.OPEN
    assert not breaker.allow_request()


def test_breaker_lets_exactly_one_probe_through_after_the_cooldown():
    clock = _Clock()
    breaker = _breaker(clock)
    for _ in range(3):
        breaker.record_failure(FailureKind.TRANSIENT)

    clock.now += 29
    assert not breaker.allow_request()

    clock.now += 2
    assert breaker.allow_request()
    assert breaker.state is BreakerState.HALF_OPEN
    assert not breaker.allow_request(), "a second caller must not become a second probe"


def test_a_successful_probe_closes_the_breaker():
    clock = _Clock()
    breaker = _breaker(clock)
    for _ in range(3):
        breaker.record_failure(FailureKind.TRANSIENT)
    clock.now += 31
    assert breaker.allow_request()

    breaker.record_success()

    assert breaker.state is BreakerState.CLOSED
    assert breaker.allow_request()


def test_a_failed_probe_reopens_for_a_full_cooldown():
    clock = _Clock()
    breaker = _breaker(clock)
    for _ in range(3):
        breaker.record_failure(FailureKind.TRANSIENT)
    clock.now += 31
    assert breaker.allow_request()

    breaker.record_failure(FailureKind.TRANSIENT)

    assert breaker.state is BreakerState.OPEN
    clock.now += 29
    assert not breaker.allow_request()
    clock.now += 2
    assert breaker.allow_request()


def test_a_stuck_probe_expires_so_the_breaker_cannot_wedge():
    clock = _Clock()
    breaker = _breaker(clock)
    for _ in range(3):
        breaker.record_failure(FailureKind.TRANSIENT)
    clock.now += 31
    assert breaker.allow_request()  # probe that never reports back

    clock.now += 31

    assert breaker.allow_request()


def test_a_rejected_key_opens_immediately_with_the_long_cooldown():
    clock = _Clock()
    breaker = _breaker(clock)

    breaker.record_failure(FailureKind.AUTH)

    assert breaker.state is BreakerState.OPEN
    clock.now += 599
    assert not breaker.allow_request()
    clock.now += 2
    assert breaker.allow_request()


def test_a_forced_attempt_is_refused_for_a_rejected_key_but_allowed_for_a_transient_outage():
    transient = _breaker(_Clock())
    for _ in range(3):
        transient.record_failure(FailureKind.TRANSIENT)
    rejected = _breaker(_Clock())
    rejected.record_failure(FailureKind.AUTH)

    assert transient.allow_forced()
    assert not rejected.allow_forced()


# --------------------------------------------------------------------------------------
# Failure classification
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (llm_router.ProviderHTTPError("openai", 401, "bad key"), FailureKind.AUTH),
        (llm_router.ProviderHTTPError("openai", 403, "forbidden"), FailureKind.AUTH),
        (llm_router.ProviderHTTPError("openai", 429, "slow down"), FailureKind.TRANSIENT),
        (llm_router.ProviderHTTPError("openai", 503, "down"), FailureKind.TRANSIENT),
        (llm_router.ProviderHTTPError("openai", 400, "bad schema"), FailureKind.REQUEST),
        (_gemini_error(401), FailureKind.AUTH),
        (_gemini_error(400, "API key not valid. Please pass a valid API key."), FailureKind.AUTH),
        (_gemini_error(400, "too many states for serving"), FailureKind.REQUEST),
        (_gemini_error(503), FailureKind.TRANSIENT),
        (httpx.ReadTimeout("slow"), FailureKind.TRANSIENT),
        (httpx.ConnectError("refused"), FailureKind.TRANSIENT),
        (ValueError("not json"), FailureKind.BAD_OUTPUT),
        (RuntimeError("???"), FailureKind.TRANSIENT),
    ],
)
def test_failure_classification(exc, kind):
    assert llm_router.classify_failure(exc) is kind


# --------------------------------------------------------------------------------------
# generate_json routing
# --------------------------------------------------------------------------------------


class _Wire:
    """Records requests per provider host and replays scripted HTTP responses."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.script: dict[str, list] = {"api.openai.com": [], "api.deepseek.com": []}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        queue = self.script[request.url.host]
        outcome = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(outcome, Exception):
            raise outcome
        status, body = outcome
        return httpx.Response(status, json=body)

    def count(self, host: str) -> int:
        return sum(1 for r in self.requests if r.url.host == host)

    def sent(self, host: str) -> dict:
        return json.loads(next(r for r in self.requests if r.url.host == host).content)


def _ok(text: str) -> tuple[int, dict]:
    content = json.dumps({"text": text})
    return 200, {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}


def _fail(status: int, message: str = "nope") -> tuple[int, dict]:
    return status, {"error": {"message": message}}


@pytest.fixture
def wire(monkeypatch):
    llm_router.reset_breakers()
    wire = _Wire()
    monkeypatch.setattr(llm_router, "_http_client", lambda: httpx.Client(transport=httpx.MockTransport(wire.handler)))
    monkeypatch.setattr(settings, "openai_api_key", "sk-openai")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "gemini-key")
    monkeypatch.setattr(settings, "deepseek_api_key", "sk-deepseek")
    monkeypatch.setattr(settings, "llm_provider_order", "openai,gemini,deepseek")
    monkeypatch.setattr(settings, "llm_breaker_failure_threshold", 3)
    monkeypatch.setattr(settings, "llm_breaker_recovery_seconds", 30.0)
    monkeypatch.setattr(settings, "observability_metrics_enabled", False)
    yield wire
    llm_router.reset_breakers()


@pytest.fixture
def gemini(monkeypatch):
    """Stub for the Gemini leg; `outcomes` are replayed, the last one repeats."""

    class _Gemini:
        def __init__(self) -> None:
            self.calls = 0
            self.outcomes: list = [Answer(text="from gemini")]

        def __call__(self, *_args, **_kwargs):
            self.calls += 1
            outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    stub = _Gemini()
    monkeypatch.setattr(gemini_client, "generate_json", stub)
    return stub


def _generate():
    return llm_router.generate_json("câu hỏi", Answer, "hệ thống")


def test_openai_serves_the_request_first_and_nothing_else_is_called(wire, gemini):
    wire.script["api.openai.com"] = [_ok("from openai")]

    assert _generate() == Answer(text="from openai")

    assert gemini.calls == 0
    assert wire.count("api.deepseek.com") == 0
    sent = wire.sent("api.openai.com")
    assert sent["response_format"]["type"] == "json_schema"
    assert sent["messages"][0] == {"role": "system", "content": "hệ thống"}
    assert sent["messages"][-1] == {"role": "user", "content": "câu hỏi"}


def test_an_invalid_openai_key_falls_back_to_gemini_and_stops_calling_openai(wire, gemini):
    wire.script["api.openai.com"] = [_fail(401, "Incorrect API key provided")]

    assert _generate() == Answer(text="from gemini")
    assert _generate() == Answer(text="from gemini")

    assert wire.count("api.openai.com") == 1, "the breaker must open on the first rejected key"
    assert llm_router.get_breaker("openai").state is BreakerState.OPEN
    assert gemini.calls == 2


def test_repeated_server_errors_open_the_breaker_only_at_the_threshold(wire, gemini):
    wire.script["api.openai.com"] = [_fail(503)]

    for _ in range(3):
        assert _generate() == Answer(text="from gemini")
    assert wire.count("api.openai.com") == 3
    assert llm_router.get_breaker("openai").state is BreakerState.OPEN

    assert _generate() == Answer(text="from gemini")
    assert wire.count("api.openai.com") == 3, "an open breaker must not spend a request on a dead provider"


def test_a_timeout_falls_through_to_the_next_provider(wire, gemini):
    wire.script["api.openai.com"] = [httpx.ReadTimeout("slow")]

    assert _generate() == Answer(text="from gemini")


def test_deepseek_is_the_last_resort_and_gets_the_schema_in_the_prompt(wire, gemini):
    wire.script["api.openai.com"] = [_fail(500)]
    gemini.outcomes = [_gemini_error(503)]
    wire.script["api.deepseek.com"] = [_ok("from deepseek")]

    assert _generate() == Answer(text="from deepseek")

    sent = wire.sent("api.deepseek.com")
    assert sent["response_format"] == {"type": "json_object"}
    assert "JSON Schema" in sent["messages"][0]["content"]
    assert "hệ thống" in sent["messages"][0]["content"]
    assert "text" in sent["messages"][0]["content"]


def test_when_every_provider_fails_the_error_names_them_and_keeps_the_gemini_cause(wire, gemini):
    wire.script["api.openai.com"] = [_fail(500)]
    wire.script["api.deepseek.com"] = [_fail(502)]
    quota = _gemini_error(429, "quota")
    gemini.outcomes = [quota]

    with pytest.raises(LLMUnavailableError) as raised:
        _generate()

    assert "openai=transient" in str(raised.value)
    assert "gemini=transient" in str(raised.value)
    assert "deepseek=transient" in str(raised.value)
    assert raised.value.__cause__ is quota
    assert gemini_client.is_gemini_quota_error(raised.value)


def test_a_single_configured_provider_re_raises_its_own_error(wire, gemini, monkeypatch):
    """Existing callers inspect the SDK error; with nothing to fall back to, do not wrap it."""
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    error = _gemini_error(503)
    gemini.outcomes = [error]

    with pytest.raises(genai_errors.APIError) as raised:
        _generate()

    assert raised.value is error


def test_a_request_level_error_falls_through_without_tripping_the_breaker(wire, gemini):
    wire.script["api.openai.com"] = [_fail(400, "schema too complex")]

    for _ in range(5):
        assert _generate() == Answer(text="from gemini")

    assert wire.count("api.openai.com") == 5
    assert llm_router.get_breaker("openai").state is BreakerState.CLOSED


def test_unparseable_output_falls_through_to_the_next_provider(wire, gemini):
    wire.script["api.openai.com"] = [(200, {"choices": [{"message": {"content": "not json"}}]})]

    assert _generate() == Answer(text="from gemini")
    assert llm_router.get_breaker("openai").state is BreakerState.CLOSED


def test_every_provider_returning_nothing_keeps_the_none_contract(wire, gemini):
    wire.script["api.openai.com"] = [(200, {"choices": [{"message": {"content": ""}}]})]
    wire.script["api.deepseek.com"] = [(200, {"choices": [{"message": {"content": ""}}]})]
    gemini.outcomes = [None]

    assert _generate() is None


def test_a_recovered_provider_is_probed_after_the_cooldown_and_takes_over_again(wire, gemini, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(llm_router, "_now", clock)
    wire.script["api.openai.com"] = [_fail(401), _ok("from openai")]

    assert _generate() == Answer(text="from gemini")
    assert wire.count("api.openai.com") == 1

    clock.now += 601  # past the auth cooldown
    assert _generate() == Answer(text="from openai")
    assert llm_router.get_breaker("openai").state is BreakerState.CLOSED
    assert _generate() == Answer(text="from openai")


def test_when_every_provider_is_circuit_open_a_transient_one_is_still_tried(wire, gemini, monkeypatch):
    """Failing without calling anything is a guaranteed failure; a blip must not cause 30s of outage."""
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    gemini.outcomes = [_gemini_error(503), _gemini_error(503), _gemini_error(503), Answer(text="back")]

    for _ in range(3):
        with pytest.raises(genai_errors.APIError):
            _generate()
    assert llm_router.get_breaker("gemini").state is BreakerState.OPEN

    assert _generate() == Answer(text="back")
    assert llm_router.get_breaker("gemini").state is BreakerState.CLOSED


def test_when_every_provider_rejected_its_key_nothing_is_called_again(wire, gemini):
    wire.script["api.openai.com"] = [_fail(401)]
    wire.script["api.deepseek.com"] = [_fail(401)]
    gemini.outcomes = [_gemini_error(400, "API key not valid. Please pass a valid API key.")]

    with pytest.raises(LLMUnavailableError):
        _generate()
    calls = (wire.count("api.openai.com"), wire.count("api.deepseek.com"), gemini.calls)

    with pytest.raises(LLMUnavailableError):
        _generate()

    assert (wire.count("api.openai.com"), wire.count("api.deepseek.com"), gemini.calls) == calls


def test_providers_without_a_key_are_skipped_and_order_is_configurable(wire, gemini, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "llm_provider_order", "deepseek, bogus ,gemini,deepseek")
    wire.script["api.deepseek.com"] = [_ok("from deepseek")]

    assert llm_router.configured_providers(settings) == ["deepseek", "gemini"]
    assert _generate() == Answer(text="from deepseek")
    assert wire.count("api.openai.com") == 0


def test_with_no_keys_at_all_the_error_says_what_to_configure(wire, gemini, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "deepseek_api_key", "")

    with pytest.raises(LLMNotConfiguredError, match="OPENAI_API_KEY"):
        _generate()


def test_the_api_key_is_sent_as_a_header_and_never_logged(wire, gemini, caplog):
    wire.script["api.openai.com"] = [_fail(500, "server error")]

    with caplog.at_level("DEBUG"):
        _generate()

    assert wire.requests[0].headers["authorization"] == "Bearer sk-openai"
    assert "sk-openai" not in caplog.text
    assert "gemini-key" not in caplog.text


def test_breaker_status_lists_configured_providers_in_fallback_order(wire, gemini):
    wire.script["api.openai.com"] = [_fail(401)]
    _generate()

    status = llm_router.breaker_status()

    assert [entry["provider"] for entry in status] == ["openai", "gemini", "deepseek"]
    assert status[0]["state"] == "open"
    assert status[0]["open_reason"] == "auth"
    assert status[1]["state"] == "closed"
