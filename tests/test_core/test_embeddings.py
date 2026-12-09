import json

import httpx
import pytest

from backend.core import embeddings
from backend.core.config import settings

DIM = 4


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "local")
    monkeypatch.setattr(settings, "embedding_model", "BAAI/bge-m3")
    monkeypatch.setattr(settings, "embedding_dimensions", DIM)
    monkeypatch.setattr(settings, "embedding_base_url", "http://embed.test/v1/")
    monkeypatch.setattr(settings, "embedding_api_key", "")
    monkeypatch.setattr(settings, "embedding_query_prefix", "")
    monkeypatch.setattr(settings, "embedding_document_prefix", "")
    monkeypatch.setattr(embeddings.time, "sleep", lambda _seconds: None)
    embeddings.clear_query_embedding_cache()
    yield
    embeddings.clear_query_embedding_cache()
    monkeypatch.setattr(embeddings, "_http", None)


def _serve(monkeypatch, handler):
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    monkeypatch.setattr(embeddings, "_http", httpx.Client(transport=httpx.MockTransport(wrapped)))
    return calls


def _ok(vectors):
    return httpx.Response(
        200,
        json={"data": [{"index": i, "embedding": v} for i, v in enumerate(vectors)]},
    )


def test_local_provider_posts_to_openai_style_endpoint_without_dimensions(monkeypatch):
    calls = _serve(monkeypatch, lambda request: _ok([[0.1] * DIM, [0.2] * DIM]))

    vectors = embeddings.embed_documents(["a", "b"], title="t")

    assert vectors == [[0.1] * DIM, [0.2] * DIM]
    request = calls[0]
    assert str(request.url) == "http://embed.test/v1/embeddings"
    body = json.loads(request.content)
    assert body == {"model": "BAAI/bge-m3", "input": ["a", "b"]}
    assert "authorization" not in request.headers


def test_local_provider_sends_bearer_token_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "embedding_api_key", "secret")
    calls = _serve(monkeypatch, lambda request: _ok([[0.0] * DIM]))

    embeddings.embed_query("q")

    assert calls[0].headers["authorization"] == "Bearer secret"


def test_openai_provider_sends_dimensions_and_uses_openai_key(monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "openai")
    monkeypatch.setattr(settings, "embedding_model", "text-embedding-3-small")
    monkeypatch.setattr(settings, "openai_api_key", "sk-test")
    monkeypatch.setattr(settings, "openai_base_url", "https://api.openai.test/v1")
    calls = _serve(monkeypatch, lambda request: _ok([[0.5] * DIM]))

    embeddings.embed_query("q")

    assert str(calls[0].url) == "https://api.openai.test/v1/embeddings"
    assert calls[0].headers["authorization"] == "Bearer sk-test"
    assert json.loads(calls[0].content)["dimensions"] == DIM


def test_openai_provider_without_key_is_an_embedding_error(monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "")

    with pytest.raises(embeddings.EmbeddingError, match="OPENAI_API_KEY"):
        embeddings.embed_query("q")


def test_local_provider_without_base_url_is_an_embedding_error(monkeypatch):
    monkeypatch.setattr(settings, "embedding_base_url", "")

    with pytest.raises(embeddings.EmbeddingError, match="EMBEDDING_BASE_URL"):
        embeddings.embed_query("q")


def test_prefixes_are_applied_to_queries_and_documents_separately(monkeypatch):
    monkeypatch.setattr(settings, "embedding_query_prefix", "query: ")
    monkeypatch.setattr(settings, "embedding_document_prefix", "passage: ")
    calls = _serve(monkeypatch, lambda request: _ok([[0.0] * DIM]))

    embeddings.embed_query("giá căn 2PN")
    embeddings.embed_documents(["Căn 2PN giá 3 tỷ"], title="t")

    assert json.loads(calls[0].content)["input"] == ["query: giá căn 2PN"]
    assert json.loads(calls[1].content)["input"] == ["passage: Căn 2PN giá 3 tỷ"]


def test_results_are_reordered_by_index(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            json={"data": [{"index": 1, "embedding": [2.0] * DIM}, {"index": 0, "embedding": [1.0] * DIM}]},
        )

    _serve(monkeypatch, handler)

    assert embeddings.embed_documents(["first", "second"], title="t") == [[1.0] * DIM, [2.0] * DIM]


def test_wrong_dimension_is_rejected_with_a_helpful_message(monkeypatch):
    _serve(monkeypatch, lambda request: _ok([[0.1] * (DIM + 1)]))

    with pytest.raises(embeddings.EmbeddingError, match="EMBEDDING_DIMENSIONS"):
        embeddings.embed_query("q")


def test_count_mismatch_is_rejected(monkeypatch):
    _serve(monkeypatch, lambda request: _ok([[0.1] * DIM]))

    with pytest.raises(embeddings.EmbeddingError, match="different number"):
        embeddings.embed_documents(["a", "b"], title="t")


def test_transient_status_is_retried_then_succeeds(monkeypatch):
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        return httpx.Response(503) if state["n"] == 1 else _ok([[0.3] * DIM])

    calls = _serve(monkeypatch, handler)

    assert embeddings.embed_query("q") == [0.3] * DIM
    assert len(calls) == 2


def test_client_error_is_not_retried(monkeypatch):
    calls = _serve(monkeypatch, lambda request: httpx.Response(401, json={"error": "bad key"}))

    with pytest.raises(embeddings.EmbeddingError, match="HTTP 401"):
        embeddings.embed_documents(["a"], title="t")

    assert len(calls) == 1


def test_connection_failure_becomes_embedding_error(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refused")

    calls = _serve(monkeypatch, handler)

    with pytest.raises(embeddings.EmbeddingError):
        embeddings.embed_query("q")

    assert len(calls) == 2  # query retries are bounded


def test_query_embeddings_are_memoised(monkeypatch):
    calls = _serve(monkeypatch, lambda request: _ok([[0.4] * DIM]))

    first = embeddings.embed_query("same")
    first.append(99.0)  # callers must not be able to corrupt the cache
    second = embeddings.embed_query("same")

    assert second == [0.4] * DIM
    assert len(calls) == 1


def test_empty_input_makes_no_request(monkeypatch):
    calls = _serve(monkeypatch, lambda request: _ok([]))

    assert embeddings.embed_documents([], title="t") == []
    assert calls == []


def test_gemini_provider_delegates_and_wraps_errors(monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "gemini")
    monkeypatch.setattr(embeddings.gemini_client, "embed_query", lambda query: [1.0])
    assert embeddings.embed_query("q") == [1.0]

    def boom(texts, *, title):
        raise embeddings.gemini_client.GeminiEmbeddingError("quota")

    monkeypatch.setattr(embeddings.gemini_client, "embed_documents", boom)
    with pytest.raises(embeddings.EmbeddingError, match="quota"):
        embeddings.embed_documents(["a"], title="t")


def test_cache_collection_is_rebuilt_when_embedding_dimensions_change(monkeypatch):
    from qdrant_client import QdrantClient, models

    from backend.services.chat import cache_service

    client = QdrantClient(":memory:")
    client.create_collection(
        collection_name=cache_service.CACHE_COLLECTION,
        vectors_config=models.VectorParams(size=768, distance=models.Distance.COSINE),
    )
    monkeypatch.setattr(cache_service, "get_qdrant_client", lambda: client)
    monkeypatch.setattr(cache_service, "_verified_dimensions", None)

    cache_service._ensure_cache_collection()

    size = client.get_collection(cache_service.CACHE_COLLECTION).config.params.vectors.size
    assert size == DIM
