"""Retrieval over Qdrant, filtered by each document's RBAC label — the R in RAG.

Hybrid when `hybrid_search_enabled`: a dense vector and BM25 sparse vector search
independently, fused by Reciprocal Rank Fusion. They fail in opposite directions — dense
blurs "2PN" into "3PN", BM25 matches a unit code exactly but can't read meaning — and RRF
ranks by position so neither channel's scale needs reconciling.

An optional Cohere Rerank v3.5 stage further narrows candidates when `rerank_enabled`,
scoring query and passage together rather than comparing embeddings independently. Falls
back to the cheaper identifier-overlap heuristic on a disabled flag or a failed call, so an
outage degrades quality, not availability.

Serves static ingested data only; unit inventory changes constantly and goes through
`inventory_service.lookup_inventory()` instead. Routing between the two is
`agent_pipeline`'s job.
"""

import logging
import math
import re
from collections.abc import Iterable, Sequence
from typing import Any

from qdrant_client import models

from backend.core import tracing
from backend.core.cohere_client import CohereRerankError
from backend.core.cohere_client import rerank as cohere_rerank
from backend.core.config import settings
from backend.core.embeddings import EmbeddingError, embed_query
from backend.core.enums import DocumentCategory, DocumentReviewStatus, DocumentVisibility
from backend.core.local_reranker import LocalRerankError
from backend.core.local_reranker import rerank as local_rerank
from backend.core.qdrant_client import collection_exists_cached, get_qdrant_client
from backend.core.sparse_embedding import SparseEmbeddingError, embed_query_sparse
from backend.services.documents.vector_store_service import DENSE_VECTOR, SPARSE_VECTOR
from backend.utils.text import strip_diacritics

logger = logging.getLogger(__name__)

OVERFETCH_FACTOR = 4

IDENTIFIER_WEIGHT = 0.2

_TOKEN_PATTERN = re.compile(r"\w+", re.UNICODE)
_STRONG_IDENTIFIER_PATTERN = re.compile(r"[^\W_]+(?:[-.][^\W_]+)*(?:\+[^\W_]*)?", re.UNICODE)
_BEDROOM_IDENTIFIER_PATTERN = re.compile(
    r"^(?P<count>\d+)(?:pn|br)(?P<plus>\+(?:1)?)?$",
    re.IGNORECASE,
)


class RetrievalError(RuntimeError):
    """The query could not be embedded, or Qdrant could not be queried."""


def _build_query_filter(
    *,
    visibility: DocumentVisibility,
    project_id: str | None,
    project_ids: Iterable[str] | None,
    excluded_project_ids: Iterable[str] | None,
) -> models.Filter:
    """Assemble every payload condition a retrieval must satisfy.

    Kept apart from the search itself because this is the RBAC boundary: the clearance,
    approval and currency conditions here are what stop an internal or retired document
    reaching an answer, independent of whatever the route allowed.
    """
    conditions: list[models.Condition] = [
        _visibility_condition(visibility),
        models.FieldCondition(
            key="review_status",
            match=models.MatchValue(value=DocumentReviewStatus.APPROVED),
        ),
        models.FieldCondition(
            key="is_current",
            match=models.MatchValue(value=True),
        ),
    ]
    scoped_project_ids = list(
        dict.fromkeys(value for value in (project_ids or ([project_id] if project_id else [])) if value)
    )
    project_scope: list[models.Condition] | None = None
    if scoped_project_ids:
        project_match = (
            models.MatchValue(value=scoped_project_ids[0])
            if len(scoped_project_ids) == 1
            else models.MatchAny(any=scoped_project_ids)
        )
        project_scope = [
            models.FieldCondition(key="project_id", match=project_match),
            models.IsNullCondition(is_null=models.PayloadField(key="project_id")),
        ]

    excluded_ids = list(dict.fromkeys(project_id for project_id in excluded_project_ids or [] if project_id))
    exclusions: list[models.Condition] = [
        models.FieldCondition(
            key="category",
            match=models.MatchValue(value=DocumentCategory.OTHER),
        )
    ]
    if excluded_ids:
        exclusions.append(
            models.FieldCondition(
                key="project_id",
                match=models.MatchAny(any=excluded_ids),
            )
        )

    return models.Filter(
        must=conditions,
        should=project_scope,
        must_not=exclusions,
    )


def _points_to_hits(points: Iterable[Any], *, fused: bool, bm25_only: bool = False) -> list[dict]:
    """Turn Qdrant points into the hit dicts the rest of the pipeline works with.

    `fused` selects the score scale: an RRF-fused score already lives in [0, 1], a raw
    cosine does not and is rescaled from [-1, 1]. A raw BM25 score is unbounded, so
    `bm25_only` squashes it into [0, 1) with the same ordering; it is only ever compared
    with other hits of the same query.
    """
    hits: list[dict] = []
    for point in points:
        payload = point.payload or {}
        content = payload.get("content") or ""
        if not content:
            continue
        hits.append(
            {
                "document_id": payload.get("document_id"),
                "title": payload.get("title") or "",
                "content": content,
                "page": payload.get("page"),
                "y_position": payload.get("y_position"),
                "project_id": payload.get("project_id"),
                "score": _hit_score(point.score, fused=fused, bm25_only=bm25_only),
            }
        )
    return hits


def _hit_score(raw: float, *, fused: bool, bm25_only: bool) -> float:
    if bm25_only:
        positive = max(raw, 0.0)
        return positive / (positive + 1.0)
    return raw if fused else (raw + 1.0) / 2.0


def retrieve(
    query: str,
    visibility: DocumentVisibility,
    project_id: str | None = None,
    top_k: int = 5,
    *,
    focus_query: str | None = None,
    project_ids: Iterable[str] | None = None,
    excluded_project_ids: Iterable[str] | None = None,
    rerank: bool = True,
) -> list[dict]:
    """Return retrieved chunks: [{"document_id": int, "title": str, "content": str, "score": float}, ...].

    `visibility` is **the asker's clearance level**, not a label to match exactly:
    INTERNAL (Sale/Admin) can read both internal and public documents, PUBLIC can read
    only public ones. Matching exactly would mean a Sale never sees PUBLIC documents —
    absurd, since those are precisely the ones they are allowed to send to customers.

    Returns `[]` when nothing has been ingested yet (the collection does not exist) — the
    Sale then sees the "Chưa có dữ liệu dự án" empty state rather than a system error.

    Raises `RetrievalError` when Qdrant or the embedding provider genuinely fails.
    """
    if not query.strip() or top_k <= 0:
        return []

    query_vector: list[float] | None = None
    try:
        query_vector = embed_query(query)
    except EmbeddingError as exc:
        if not settings.hybrid_search_enabled:
            logger.exception(
                "Embedding the query failed.",
                extra={"event": "retrieval.embed.failed", "project_id": project_id},
            )
            raise RetrievalError("Could not embed the query.") from exc
        # The dense channel needs the embedding provider; the BM25 channel is computed
        # locally and is already in the index. An outage, exhausted credit or rejected key
        # should cost retrieval quality, not the whole answer, so carry on with keywords only.
        logger.warning(
            "Dense query embedding failed; retrieving with the BM25 channel only.",
            exc_info=True,
            extra={"event": "retrieval.embed.degraded", "project_id": project_id},
        )
        tracing.step("retrieve.degraded", reason="dense_embedding_failed", mode="bm25_only")

    sparse_query_vector = None
    if settings.hybrid_search_enabled:
        try:
            sparse_query_vector = embed_query_sparse(query)
        except SparseEmbeddingError as exc:
            if query_vector is None:
                logger.exception(
                    "Neither the dense nor the BM25 query embedding worked.",
                    extra={"event": "retrieval.embed.failed", "project_id": project_id},
                )
                raise RetrievalError("Could not embed the query.") from exc
            logger.warning(
                "BM25 query embedding failed; retrieving with the dense channel only.",
                exc_info=True,
                extra={"event": "retrieval.sparse_embed.failed", "project_id": project_id},
            )

    query_filter = _build_query_filter(
        visibility=visibility,
        project_id=project_id,
        project_ids=project_ids,
        excluded_project_ids=excluded_project_ids,
    )
    candidate_limit = top_k * OVERFETCH_FACTOR

    client = get_qdrant_client()
    try:
        if not collection_exists_cached(client, settings.qdrant_collection):
            return []

        if query_vector is None:
            # BM25 only (dense embedding failed). `sparse_query_vector` is set here: without
            # it `retrieve` has already raised above.
            response = client.query_points(
                collection_name=settings.qdrant_collection,
                query=sparse_query_vector,
                using=SPARSE_VECTOR,
                query_filter=query_filter,
                limit=candidate_limit,
                with_payload=True,
            )
        elif sparse_query_vector is not None:
            response = client.query_points(
                collection_name=settings.qdrant_collection,
                prefetch=[
                    models.Prefetch(
                        query=query_vector,
                        using=DENSE_VECTOR,
                        filter=query_filter,
                        limit=candidate_limit,
                    ),
                    models.Prefetch(
                        query=sparse_query_vector,
                        using=SPARSE_VECTOR,
                        filter=query_filter,
                        limit=candidate_limit,
                    ),
                ],
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                query_filter=query_filter,
                limit=candidate_limit,
                with_payload=True,
            )
        else:
            response = client.query_points(
                collection_name=settings.qdrant_collection,
                query=query_vector,
                using=DENSE_VECTOR,
                query_filter=query_filter,
                limit=candidate_limit,
                with_payload=True,
            )
    except Exception as exc:
        logger.exception(
            "Qdrant query failed.",
            extra={
                "event": "retrieval.qdrant.failed",
                "project_id": project_id,
                "collection": settings.qdrant_collection,
            },
        )
        raise RetrievalError("Could not query Qdrant.") from exc

    # BM25-only results skip the identifier heuristic for the same reason fused ones do:
    # BM25 already matches codes exactly.
    fused = sparse_query_vector is not None

    hits = _points_to_hits(response.points, fused=fused, bm25_only=query_vector is None)

    ranked = _rerank(query, hits, fused=fused, top_k=top_k, allow_provider=rerank)
    return _select_context(focus_query or query, ranked, top_k=top_k)


# A question naming more projects than this is searched in one filtered call instead of one per
# project: each extra call costs an embedding, a Qdrant query and a rerank.
SPLIT_MAX_PROJECTS = 3


def _interleave(pools: list[list[dict]], top_k: int) -> list[dict]:
    """Round-robin merge, dropping repeats, so every pool contributes its best hits first."""
    merged: list[dict] = []
    seen: set[tuple[object, str]] = set()
    for rank in range(max((len(pool) for pool in pools), default=0)):
        for pool in pools:
            if rank >= len(pool):
                continue
            hit = pool[rank]
            key = (hit.get("document_id"), str(hit.get("content", ""))[:80])
            if key not in seen:
                seen.add(key)
                merged.append(hit)
    return merged[:top_k]


def retrieve_hops(
    steps: list[tuple[str, bool]],
    visibility: DocumentVisibility,
    top_k: int = 5,
    *,
    excluded_project_ids: Iterable[str] | None = None,
) -> list[dict]:
    """Search dependent steps in order, narrowing a later step to the project the first one found.

    `steps` is [(query, depends_on_previous), ...]. Step 1 is searched unfiltered. A step marked
    dependent is filtered to the project of step 1's best hit, because its own wording names no
    project ("vay 70% ân hạn đến khi nào" matches every project's loan terms). Independent steps,
    or a first hit whose document is not linked to a project, are searched unfiltered. Results are
    interleaved so each step keeps its best hits. The first step is not reranked (it only has to
    name the project, which the fused retrieval score already does), so a two-step question pays for
    one rerank, not two.
    """
    pools: list[list[dict]] = []
    found_project: str | None = None
    for index, (step_query, depends) in enumerate(steps):
        scope = [found_project] if depends and found_project else None
        hits = retrieve(
            step_query,
            visibility,
            None,
            top_k,
            project_ids=scope,
            excluded_project_ids=excluded_project_ids,
            # Step 1 only has to name the project: skip the paid, ~0.7s cross-encoder for it.
            rerank=index > 0,
        )
        pools.append(hits)
        if index == 0 and hits:
            found_project = hits[0].get("project_id")
    return _interleave(pools, top_k)


def retrieve_per_project(
    query: str,
    visibility: DocumentVisibility,
    scopes: list[list[str]],
    top_k: int = 5,
    *,
    focus_query: str | None = None,
    excluded_project_ids: Iterable[str] | None = None,
) -> list[dict]:
    """One filtered retrieval per named project, merged so each project keeps its best hits.

    A comparison ("so sánh giá The Beverly và The London") needs a passage from *each* side. One
    search filtered to both projects can be filled by whichever side matches the wording better and
    leave the other without a single hit; searching them separately and interleaving the results
    cannot. `scopes` holds one list of project ids per named project (the project plus its
    children), and each search asks for `ceil(top_k / n)` hits so the merge fills `top_k`.
    """
    if not scopes:
        return []
    per_project = -(-top_k // len(scopes))
    pools = [
        retrieve(
            query,
            visibility,
            None,
            per_project,
            focus_query=focus_query,
            project_ids=scope,
            excluded_project_ids=excluded_project_ids,
        )
        for scope in scopes
    ]
    return _interleave(pools, top_k)


def _visibility_condition(visibility: DocumentVisibility) -> models.Condition:
    """The second RBAC layer: guarding the route alone is not enough.

    Without filtering here, INTERNAL documents would still reach the context and the LLM
    would read internal content out to a customer, all while the route itself looked
    perfectly "safe".
    """
    if visibility == DocumentVisibility.PUBLIC:
        allowed = [DocumentVisibility.PUBLIC.value]
    else:
        allowed = [DocumentVisibility.INTERNAL.value, DocumentVisibility.PUBLIC.value]

    return models.FieldCondition(key="visibility", match=models.MatchAny(any=allowed))


def _identifiers(text: str) -> set[str]:
    """Tokens containing a digit: '2PN', 'OP3', '2024', 'Q1'.

    Embeddings capture meaning well but blur exactly these codes — '2PN' and '3PN' sit
    almost on top of each other in vector space despite being entirely different unit
    types. This is the one signal worth rescuing with keyword matching.
    """
    return {token.lower() for token in _TOKEN_PATTERN.findall(text) if any(c.isdigit() for c in token)}


def rerank_is_misconfigured() -> bool:
    """True when reranking is switched on with the Cohere provider but no Cohere key.

    The local provider needs no key; whether its server is reachable only shows at call
    time, where a failure is traced as `degraded`.
    """
    return settings.rerank_enabled and settings.rerank_provider == "cohere" and not settings.cohere_api_key


def warn_if_rerank_misconfigured() -> None:
    """Startup warning for `RERANK_ENABLED=true` with `RERANK_PROVIDER=cohere` and no key.

    Without it the flag is silently inert: every query falls back to the local heuristic
    and nothing in the logs says the operator's setting is not in effect.
    """
    if rerank_is_misconfigured():
        logger.warning(
            "RERANK_ENABLED is true with RERANK_PROVIDER=cohere but COHERE_API_KEY is empty; "
            "reranking is inactive and retrieval falls back to the local heuristic ranker.",
            extra={"event": "retrieval.rerank.misconfigured"},
        )


def _rerank(
    query: str,
    hits: list[dict],
    fused: bool = False,
    top_k: int | None = None,
    *,
    allow_provider: bool = True,
) -> list[dict]:
    """Re-order candidates, preferring the Cohere cross-encoder when it is enabled.

    The cross-encoder scores query+passage jointly, so it replaces both the RRF pass-
    through and the identifier heuristic below when available — it is strictly more
    accurate than either. `_rerank_with_provider` returns None on any failure (network error,
    empty response), and this function falls back to the previous behaviour rather than
    letting a Cohere outage take retrieval down with it.

    Three things leave the trace's `rerank` step marked differently:
    - `skipped=True`: no more candidates than `top_k`, so the cross-encoder could only
      reorder what is selected anyway — not worth a paid, latency-adding API call;
    - `degraded=True`: rerank is enabled but did not run (missing Cohere key, or the
      provider - Cohere or the local server - failed);
    - neither: rerank is simply off.

    `allow_provider=False` is the caller declining the paid call (the first step of a multi-hop
    search only has to name a project), which is not a degradation.
    """
    if not settings.rerank_enabled or not allow_provider:
        tracing.step("rerank", ranker="heuristic", candidate_count=len(hits), degraded=False)
        return _rerank_heuristic(query, hits, fused=fused)

    if top_k is not None and len(hits) <= top_k:
        tracing.step(
            "rerank",
            ranker="heuristic",
            candidate_count=len(hits),
            degraded=False,
            skipped=True,
            reason="candidates_within_top_k",
        )
        return _rerank_heuristic(query, hits, fused=fused)

    provider = settings.rerank_provider
    if rerank_is_misconfigured():
        tracing.step(
            "rerank",
            ranker="heuristic",
            candidate_count=len(hits),
            degraded=True,
            reason="cohere_api_key_missing",
        )
        return _rerank_heuristic(query, hits, fused=fused)

    reranked = _rerank_with_provider(query, hits)
    if reranked is not None:
        tracing.step("rerank", ranker=provider, candidate_count=len(hits))
        return reranked

    tracing.step("rerank", ranker="heuristic", candidate_count=len(hits), degraded=True, reason=f"{provider}_failed")
    return _rerank_heuristic(query, hits, fused=fused)


def _rerank_with_provider(query: str, hits: list[dict]) -> list[dict] | None:
    """Score every candidate with the configured cross-encoder; None means "fall back"."""
    if not hits:
        return hits

    provider = settings.rerank_provider
    contents = [hit["content"] for hit in hits]
    try:
        scored = local_rerank(query, contents) if provider == "local" else cohere_rerank(query, contents)
    except (CohereRerankError, LocalRerankError):
        logger.warning(
            "Rerank (%s) failed; falling back to the identifier heuristic.",
            provider,
            exc_info=True,
            extra={"event": "retrieval.rerank.failed", "provider": provider, "candidate_count": len(hits)},
        )
        return None

    if not _valid_rerank_results(scored, candidate_count=len(hits)):
        logger.warning(
            "Rerank (%s) returned invalid indexes; falling back to the identifier heuristic.",
            provider,
            extra={"event": "retrieval.rerank.invalid", "provider": provider, "candidate_count": len(hits)},
        )
        return None

    reordered = []
    for index, relevance_score in scored:
        hit = dict(hits[index])
        hit["score"] = round(relevance_score, 6)
        reordered.append(hit)
    return reordered


def _valid_rerank_results(scored: Sequence[tuple[int, float]], *, candidate_count: int) -> bool:
    """Cohere is asked to score every candidate, so require one valid index for each."""
    indexes = [index for index, _score in scored]
    return (
        len(indexes) == candidate_count
        and len(set(indexes)) == candidate_count
        and all(isinstance(index, int) and 0 <= index < candidate_count for index in indexes)
        and all(isinstance(score, int | float) and math.isfinite(score) for _index, score in scored)
    )


def _rerank_heuristic(query: str, hits: list[dict], fused: bool = False) -> list[dict]:
    """Re-order by vector score, boosting passages that match codes from the question.

    Skipped once results are fused: BM25 already matches codes properly, and RRF scores
    (~1/60 per channel) are too small for this 0-1 overlap ratio without swamping them and
    discarding the fusion ranking. The fallback for when Cohere Rerank is unavailable.
    """
    if fused:
        return hits

    wanted = _identifiers(query)
    if not wanted:
        return sorted(hits, key=lambda hit: hit["score"], reverse=True)

    for hit in hits:
        overlap = len(wanted & _identifiers(hit["content"])) / len(wanted)
        hit["score"] = round(
            (1 - IDENTIFIER_WEIGHT) * hit["score"] + IDENTIFIER_WEIGHT * overlap,
            6,
        )

    return sorted(hits, key=lambda hit: hit["score"], reverse=True)


def _select_context(query: str, hits: list[dict], *, top_k: int) -> list[dict]:
    """Choose a compact, non-redundant context after all retrieval scoring.

    Identifiers are exact where ranking models are fuzzy: a passage naming "2PN" must
    precede an otherwise semantic-near "3PN" one. A second pass removes near-duplicate
    overlap and enforces a context budget — never truncating a chunk, always keeping the
    best hit even past budget.
    """
    if not hits or top_k <= 0:
        return []

    ordered = _prioritize_identifier_coverage(query, hits)
    selected: list[dict] = []
    selected_tokens: list[tuple[object, set[str]]] = []
    used_chars = 0
    duplicate_count = 0
    budget_count = 0

    for hit in ordered:
        content = str(hit.get("content") or "").strip()
        if not content:
            continue

        tokens = _content_tokens(content)
        document_id = hit.get("document_id")
        if document_id is not None and any(
            document_id == existing_document_id and _near_duplicate(tokens, existing_tokens)
            for existing_document_id, existing_tokens in selected_tokens
        ):
            duplicate_count += 1
            continue

        if selected and used_chars + len(content) > settings.rag_max_context_chars:
            budget_count += 1
            continue

        selected.append(hit)
        selected_tokens.append((document_id, tokens))
        used_chars += len(content)
        if len(selected) == top_k:
            break

    if duplicate_count or budget_count:
        logger.debug(
            "RAG context selection removed redundant or over-budget candidates.",
            extra={
                "event": "retrieval.context.selected",
                "candidate_count": len(hits),
                "selected_count": len(selected),
                "duplicate_count": duplicate_count,
                "budget_count": budget_count,
                "context_chars": used_chars,
            },
        )

    return selected


def _prioritize_identifier_coverage(query: str, hits: list[dict]) -> list[dict]:
    """Stable-sort strong exact identifiers ahead of fuzzy relevance scores.

    Pure numbers are deliberately excluded here: a year or budget is useful as a small
    heuristic signal, but must not make an unrelated paragraph outrank a semantically
    correct one. Product/unit codes such as ``2PN`` and ``OP3`` contain both letters and
    digits and are safe enough to act as hard ordering constraints.
    """
    wanted = _strong_identifiers(query)
    if not wanted:
        return hits

    return sorted(
        hits,
        key=lambda hit: len(wanted & _strong_identifiers(str(hit.get("content") or ""))) / len(wanted),
        reverse=True,
    )


def _strong_identifiers(text: str) -> set[str]:
    tokens = {_normalise_identifier(match.group(0)) for match in _STRONG_IDENTIFIER_PATTERN.finditer(text)}
    return {
        token
        for token in tokens
        if any(character.isalpha() for character in token) and any(character.isdigit() for character in token)
    }


def _normalise_identifier(token: str) -> str:
    """Collapse equivalent Vietnamese/English real-estate unit labels.

    The corpus commonly uses ``BR`` while users type ``PN``; ``2BR+`` and ``2PN+1``
    likewise name the same layout. This normalisation is intentionally narrow so an
    arbitrary product code is never rewritten by accident.
    """
    lowered = token.lower()
    bedroom = _BEDROOM_IDENTIFIER_PATTERN.fullmatch(lowered)
    if bedroom is None:
        return lowered
    plus = "+1" if bedroom.group("plus") else ""
    return f"{bedroom.group('count')}br{plus}"


def _content_tokens(text: str) -> set[str]:
    return set(_TOKEN_PATTERN.findall(strip_diacritics(text)))


def _near_duplicate(left: set[str], right: set[str]) -> bool:
    if left == right:
        return bool(left)
    if min(len(left), len(right)) < 8:
        return False
    union = left | right
    return bool(union) and len(left & right) / len(union) >= settings.rag_duplicate_similarity_threshold
