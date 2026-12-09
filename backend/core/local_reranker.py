"""Self-hosted cross-encoder reranking through Hugging Face text-embeddings-inference.

The same job as `cohere_client.rerank` - score every candidate against the question
jointly - but on a model we run ourselves (BAAI/bge-reranker-v2-m3 in docker-compose, the
`reranker` service), so it costs no API quota and no passage leaves the deployment. The
price is CPU latency and about 2-3 GB of RAM, which is why it is a compose profile rather
than a default service and why `scripts/eval_retrieval.py` measures it before it is kept.

Returns the same `[(original_index, relevance_score)]` shape as the Cohere client so the
caller does not care which provider answered.
"""

import logging

import httpx

from backend.core.config import settings

logger = logging.getLogger(__name__)


class LocalRerankError(RuntimeError):
    """The local reranker did not return a usable reranking."""


def rerank(query: str, documents: list[str], *, top_n: int | None = None) -> list[tuple[int, float]]:
    """Rerank `documents` against `query`, best first, via TEI's `POST /rerank`."""
    if not documents:
        return []

    url = settings.rerank_base_url.rstrip("/") + "/rerank"
    try:
        response = httpx.post(
            url,
            # `truncate` keeps one over-long chunk from failing the whole batch.
            json={"query": query, "texts": documents, "truncate": True},
            timeout=settings.rerank_local_timeout_seconds,
        )
        response.raise_for_status()
        payload = response.json()
        results = [(int(item["index"]), float(item["score"])) for item in payload]
    except Exception as exc:
        logger.exception(
            "Local rerank call failed.",
            extra={"event": "local_rerank.failed", "url": url, "doc_count": len(documents)},
        )
        raise LocalRerankError("Local rerank request failed.") from exc

    if not results:
        raise LocalRerankError("The local reranker returned no results.")

    ordered = sorted(results, key=lambda item: item[1], reverse=True)
    return ordered[:top_n] if top_n else ordered
