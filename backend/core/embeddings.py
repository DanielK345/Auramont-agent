"""Dense text embeddings behind one interface, with a choice of provider.

Providers (`EMBEDDING_PROVIDER`):

- ``gemini``  - Google `gemini-embedding-001` through `gemini_client` (the original setup).
- ``openai``  - OpenAI `/embeddings` (`text-embedding-3-*` accept a `dimensions` parameter).
- ``local``   - any OpenAI-compatible embeddings server you run yourself, e.g. Hugging Face
  text-embeddings-inference (the `embeddings` service in docker-compose, serving
  `BAAI/bge-m3`), Ollama (`/v1`) or vLLM. No API key is needed unless the server asks for one.

Everything that embeds text calls `embed_documents` / `embed_query` here and catches
`EmbeddingError`, so the provider can change without touching retrieval, caching or ingestion.

Vectors from different models are not comparable. Changing provider, model or dimensions means
pointing `QDRANT_COLLECTION` at a new collection and re-indexing every document; the semantic
cache collection is rebuilt automatically (see `cache_service`).
"""

import logging
import threading
import time
from collections import OrderedDict
from typing import Any

import httpx

from backend.core import gemini_client
from backend.core.config import settings

logger = logging.getLogger(__name__)

_QUERY_CACHE_SIZE = 512
_RETRY_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}
_DOCUMENT_MAX_ATTEMPTS = 3
_QUERY_MAX_ATTEMPTS = 2
_RETRY_BASE_DELAY_SECONDS = 0.5

_query_cache: "OrderedDict[str, list[float]]" = OrderedDict()
_query_cache_lock = threading.Lock()

_http: httpx.Client | None = None
_http_lock = threading.Lock()


class EmbeddingError(RuntimeError):
    """The configured provider did not return usable embeddings."""


def embed_documents(texts: list[str], *, title: str) -> list[list[float]]:
    """Embed document chunks for storage in Qdrant."""
    if not texts:
        return []
    if settings.embedding_provider == "gemini":
        try:
            return gemini_client.embed_documents(texts, title=title)
        except gemini_client.GeminiEmbeddingError as exc:
            raise EmbeddingError(str(exc)) from exc

    prefix = settings.embedding_document_prefix
    return _embed_http([prefix + text for text in texts], max_attempts=_DOCUMENT_MAX_ATTEMPTS)


def embed_query(query: str) -> list[float]:
    """Embed a search query, reusing recent identical queries (see `gemini_client.embed_query`)."""
    if settings.embedding_provider == "gemini":
        try:
            return gemini_client.embed_query(query)
        except gemini_client.GeminiEmbeddingError as exc:
            raise EmbeddingError(str(exc)) from exc

    key = f"{settings.embedding_provider}:{settings.embedding_model}:{settings.embedding_dimensions}:{query}"
    with _query_cache_lock:
        cached = _query_cache.get(key)
        if cached is not None:
            _query_cache.move_to_end(key)
            return list(cached)

    vector = _embed_http([settings.embedding_query_prefix + query], max_attempts=_QUERY_MAX_ATTEMPTS)[0]

    with _query_cache_lock:
        _query_cache[key] = list(vector)
        _query_cache.move_to_end(key)
        while len(_query_cache) > _QUERY_CACHE_SIZE:
            _query_cache.popitem(last=False)
    return list(vector)


def clear_query_embedding_cache() -> None:
    """Drop every memoised query embedding (tests, and after a model/dimension change)."""
    with _query_cache_lock:
        _query_cache.clear()
    gemini_client.clear_query_embedding_cache()


def _http_client() -> httpx.Client:
    global _http
    with _http_lock:
        if _http is None:
            _http = httpx.Client()
        return _http


def _endpoint() -> tuple[str, dict[str, str], bool]:
    """Return (url, headers, send_dimensions) for the configured HTTP provider."""
    if settings.embedding_provider == "openai":
        if not settings.openai_api_key:
            raise EmbeddingError("EMBEDDING_PROVIDER=openai needs OPENAI_API_KEY.")
        return (
            settings.openai_base_url.rstrip("/") + "/embeddings",
            {"Authorization": f"Bearer {settings.openai_api_key}"},
            True,
        )

    if not settings.embedding_base_url:
        raise EmbeddingError("EMBEDDING_PROVIDER=local needs EMBEDDING_BASE_URL (e.g. http://localhost:8081/v1).")
    headers = {"Authorization": f"Bearer {settings.embedding_api_key}"} if settings.embedding_api_key else {}
    # Self-hosted servers fix their own output size; sending `dimensions` makes some reject the call.
    return settings.embedding_base_url.rstrip("/") + "/embeddings", headers, False


def _embed_http(texts: list[str], *, max_attempts: int) -> list[list[float]]:
    url, headers, send_dimensions = _endpoint()
    body: dict[str, Any] = {"model": settings.embedding_model, "input": texts}
    if send_dimensions:
        body["dimensions"] = settings.embedding_dimensions

    payload: Any = None
    for attempt in range(1, max_attempts + 1):
        is_last_attempt = attempt == max_attempts
        try:
            response = _http_client().post(
                url,
                json=body,
                headers=headers,
                timeout=settings.embedding_timeout_seconds,
            )
        except httpx.HTTPError as exc:
            if is_last_attempt:
                _log_failure(texts, attempt, error=type(exc).__name__)
                raise EmbeddingError(f"Embedding request failed: {type(exc).__name__}.") from exc
            time.sleep(_RETRY_BASE_DELAY_SECONDS * attempt)
            continue

        if response.status_code in _RETRY_STATUS_CODES and not is_last_attempt:
            time.sleep(_RETRY_BASE_DELAY_SECONDS * attempt)
            continue
        if response.status_code >= 400:
            _log_failure(texts, attempt, status_code=response.status_code)
            raise EmbeddingError(f"Embedding request failed with HTTP {response.status_code}.")

        try:
            payload = response.json()
        except ValueError as exc:
            raise EmbeddingError("Embedding server returned a non-JSON response.") from exc
        break

    return _parse_vectors(payload, expected=len(texts))


def _parse_vectors(payload: Any, *, expected: int) -> list[list[float]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list) or not data:
        raise EmbeddingError("Embedding server returned no embeddings.")

    # The API returns one item per input with an `index`; do not trust list order alone.
    try:
        ordered = sorted(data, key=lambda item: item.get("index", 0))
        vectors = [[float(value) for value in item["embedding"]] for item in ordered]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise EmbeddingError("Embedding server returned a malformed embedding.") from exc

    if len(vectors) != expected:
        raise EmbeddingError("Embedding server returned a different number of embeddings than inputs.")
    if any(len(vector) != settings.embedding_dimensions for vector in vectors):
        raise EmbeddingError(
            f"Embedding has {len(vectors[0])} dimensions but EMBEDDING_DIMENSIONS={settings.embedding_dimensions}."
        )
    return vectors


def _log_failure(texts: list[str], attempt: int, **extra: Any) -> None:
    logger.error(
        "Embedding call failed.",
        extra={
            "event": "embedding.failed",
            "provider": settings.embedding_provider,
            "model": settings.embedding_model,
            "input_count": len(texts),
            "attempt": attempt,
            **extra,
        },
    )
