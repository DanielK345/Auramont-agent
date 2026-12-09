"""GET /api/v1/llm/status and the "LLM is down" chat reply."""

import pytest

from backend.core import llm_router
from backend.core.config import settings
from backend.services.chat import agent_pipeline


@pytest.fixture(autouse=True)
def _providers(monkeypatch):
    llm_router.reset_breakers()
    monkeypatch.setattr(settings, "openai_api_key", "sk-openai")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "gemini-key")
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    monkeypatch.setattr(settings, "llm_provider_order", "openai,gemini,deepseek")
    monkeypatch.setattr(settings, "openai_model", "gpt-4o-mini")
    monkeypatch.setattr(settings, "gemini_model_accurate", "gemini-2.5-flash")
    yield
    llm_router.reset_breakers()


def _open(provider: str) -> None:
    llm_router.get_breaker(provider).record_failure(llm_router.FailureKind.AUTH)


def test_status_reports_first_provider_as_active(client):
    body = client.get("/api/v1/llm/status").json()

    assert body["available"] is True
    assert body["active"] == {"provider": "openai", "model": "gpt-4o-mini"}
    assert [p["provider"] for p in body["providers"]] == ["openai", "gemini"]  # deepseek has no key


def test_status_moves_active_to_next_provider_when_breaker_opens(client):
    _open("openai")

    body = client.get("/api/v1/llm/status").json()

    assert body["available"] is True
    assert body["active"] == {"provider": "gemini", "model": "gemini-2.5-flash"}
    assert body["providers"][0]["state"] == "open"
    assert body["providers"][0]["available"] is False


def test_status_is_unavailable_when_every_provider_is_open(client):
    _open("openai")
    _open("gemini")

    body = client.get("/api/v1/llm/status").json()

    assert body["available"] is False
    assert body["active"] is None


def test_status_is_unavailable_when_no_provider_has_a_key(client, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")

    body = client.get("/api/v1/llm/status").json()

    assert body == {"available": False, "active": None, "providers": []}


def test_status_never_exposes_keys(client):
    assert "sk-openai" not in client.get("/api/v1/llm/status").text


def _generate_with(monkeypatch, exc):
    def boom(*_a, **_kw):
        raise exc

    monkeypatch.setattr(agent_pipeline, "generate_json", boom)
    return agent_pipeline._generate({"query": "giá căn 2PN?", "clearance": agent_pipeline.DocumentVisibility.PUBLIC})


def test_generation_says_llm_is_down_when_all_providers_failed(monkeypatch):
    result = _generate_with(monkeypatch, llm_router.LLMUnavailableError("all failed"))

    assert result == {"notice": agent_pipeline.LLM_UNAVAILABLE_MESSAGE}


def test_generation_says_llm_is_down_when_single_provider_error_leaves_none_usable(monkeypatch):
    _open("openai")
    _open("gemini")

    result = _generate_with(monkeypatch, RuntimeError("401 from the only provider"))

    assert result == {"notice": agent_pipeline.LLM_UNAVAILABLE_MESSAGE}


def test_generation_keeps_generic_error_when_a_provider_is_still_usable(monkeypatch):
    result = _generate_with(monkeypatch, RuntimeError("one-off glitch"))

    assert result == {"notice": agent_pipeline.GENERATION_ERROR_MESSAGE}


def test_llm_down_message_is_a_recognised_system_notice():
    assert agent_pipeline.LLM_UNAVAILABLE_MESSAGE in agent_pipeline.NOTICE_MESSAGES
