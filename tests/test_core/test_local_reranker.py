"""The local (text-embeddings-inference) reranker client and its place in `_rerank`."""

import httpx
import pytest

from backend.core import local_reranker
from backend.core.config import settings
from backend.services.chat import rag_service


def _response(payload, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload, request=httpx.Request("POST", "http://reranker/rerank"))


def test_rerank_posts_to_the_tei_endpoint_and_returns_best_first(monkeypatch):
    monkeypatch.setattr(settings, "rerank_base_url", "http://reranker:80/")
    monkeypatch.setattr(settings, "rerank_local_timeout_seconds", 2.5)
    seen = {}

    def _post(url, *, json, timeout):
        seen.update(url=url, json=json, timeout=timeout)
        return _response([{"index": 0, "score": 0.1}, {"index": 2, "score": 0.9}, {"index": 1, "score": 0.5}])

    monkeypatch.setattr(local_reranker.httpx, "post", _post)

    result = local_reranker.rerank("giá 2PN", ["a", "b", "c"])

    assert seen["url"] == "http://reranker:80/rerank"
    assert seen["json"] == {"query": "giá 2PN", "texts": ["a", "b", "c"], "truncate": True}
    assert seen["timeout"] == 2.5
    assert result == [(2, 0.9), (1, 0.5), (0, 0.1)]


def test_rerank_top_n_trims(monkeypatch):
    monkeypatch.setattr(
        local_reranker.httpx,
        "post",
        lambda *a, **k: _response([{"index": 0, "score": 0.2}, {"index": 1, "score": 0.8}]),
    )

    assert local_reranker.rerank("q", ["a", "b"], top_n=1) == [(1, 0.8)]


def test_rerank_without_documents_makes_no_call(monkeypatch):
    monkeypatch.setattr(local_reranker.httpx, "post", lambda *a, **k: pytest.fail("no request expected"))

    assert local_reranker.rerank("q", []) == []


@pytest.mark.parametrize(
    "outcome",
    [httpx.ConnectError("refused"), _response({"error": "boom"}, status=500), _response([]), _response({"x": 1})],
)
def test_rerank_failures_raise_local_rerank_error(monkeypatch, outcome):
    def _post(*_a, **_k):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(local_reranker.httpx, "post", _post)

    with pytest.raises(local_reranker.LocalRerankError):
        local_reranker.rerank("q", ["a"])


def _hits():
    return [
        {"document_id": 1, "title": "t", "page": 1, "content": "tiện ích", "score": 0.9},
        {"document_id": 2, "title": "t", "page": 1, "content": "giá 2PN", "score": 0.5},
    ]


@pytest.fixture
def local_on(monkeypatch):
    monkeypatch.setattr(settings, "rerank_enabled", True)
    monkeypatch.setattr(settings, "rerank_provider", "local")
    monkeypatch.setattr(settings, "cohere_api_key", "")
    steps = []
    monkeypatch.setattr(rag_service.tracing, "step", lambda name, **f: steps.append((name, f)))
    monkeypatch.setattr(
        rag_service, "cohere_rerank", lambda *a, **k: pytest.fail("Cohere must not be called for provider=local")
    )
    return lambda: [f for name, f in steps if name == "rerank"]


def test_local_provider_reorders_without_a_cohere_key(local_on, monkeypatch):
    monkeypatch.setattr(rag_service, "local_rerank", lambda query, docs, **k: [(1, 0.95), (0, 0.2)])

    result = rag_service._rerank("giá 2PN", _hits(), top_k=1)

    assert [hit["document_id"] for hit in result] == [2, 1]
    (step,) = local_on()
    assert step["ranker"] == "local"
    assert "degraded" not in step


def test_local_provider_failure_is_traced_degraded(local_on, monkeypatch):
    def _boom(*_a, **_k):
        raise local_reranker.LocalRerankError("down")

    monkeypatch.setattr(rag_service, "local_rerank", _boom)

    result = rag_service._rerank("giá 2PN", _hits(), top_k=1)

    assert len(result) == 2
    (step,) = local_on()
    assert step["degraded"] is True
    assert step["reason"] == "local_failed"


def test_local_provider_is_not_misconfigured_without_a_cohere_key(local_on):
    assert rag_service.rerank_is_misconfigured() is False


def test_cohere_provider_without_key_is_still_misconfigured(monkeypatch):
    monkeypatch.setattr(settings, "rerank_enabled", True)
    monkeypatch.setattr(settings, "rerank_provider", "cohere")
    monkeypatch.setattr(settings, "cohere_api_key", "")

    assert rag_service.rerank_is_misconfigured() is True
