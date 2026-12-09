"""Measure retrieval quality on the seed documents: dense-only vs hybrid vs hybrid + rerank.

Indexes `seed-data/documents/` (the conflict demo excluded) into a throw-away Qdrant
collection with the configured embedding provider, then runs every `RETRIEVAL_CASES`
question through the real `rag_service.retrieve` once per configuration and scores it:

- recall@k: the share of questions with a relevant chunk in the top k;
- MRR: mean of 1 / rank of the first relevant chunk (0 when none came back);
- latency: wall time of one `retrieve` call (query embedding + Qdrant + rerank), p50/p95.
  It excludes the LLM, so it is compared to a share of `chat_latency_budget_seconds`.

A chunk is relevant when its document title contains `relevant_doc` and its text contains
`relevant_text`. The run aborts if a case has no relevant chunk in the index at all, so a
typo in the dataset cannot show up as a retrieval miss.

Rerank is measured per provider (Cohere with its key, local bge-reranker-v2-m3 with its
server up). A provider that is not available is reported as not measured, and a call that
falls back to the heuristic is counted - such a run would otherwise just repeat "hybrid".
The report's verdict applies the rule in `_verdict`: keep a reranker only if it adds a clear
MRR gain over hybrid and its p95 leaves room for the LLM inside the chat latency budget.

Usage (embedding provider and Qdrant must be reachable; see docs/DEVELOPMENT.md):
    python scripts/eval_retrieval.py                  # everything in one go
    python scripts/eval_retrieval.py --phase 1        # dense, hybrid, Cohere; keeps the index
    python scripts/eval_retrieval.py --phase 2        # local reranker, from the kept index
    python scripts/eval_retrieval.py --phase index    # rebuild the kept index (embeddings server up)

The bge-m3 embeddings server and the bge-reranker-v2-m3 server together need more RAM than a
15 GB machine can give Docker, so they can be run one after the other. Phase 1 (embeddings up,
reranker down) also stores every question's query vector and its embedding time; phase 2
(reranker up, embeddings down) retrieves with those stored vectors and adds the stored
embedding time back to each latency, so the two phases stay comparable.
"""

import argparse
import json
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from backend.core import embeddings, tracing  # noqa: E402
from backend.core.config import settings  # noqa: E402
from backend.core.enums import DocumentVisibility  # noqa: E402
from backend.core.qdrant_client import get_qdrant_client  # noqa: E402
from backend.core.sparse_embedding import embed_documents_sparse  # noqa: E402
from backend.services.chat import rag_service  # noqa: E402
from backend.services.chat.agent_pipeline import _retrieval_query  # noqa: E402
from backend.services.documents.chunking_service import chunk_sections  # noqa: E402
from backend.services.documents.ingestion_service import texts_for_embedding  # noqa: E402
from backend.services.documents.parser_service import parse_document  # noqa: E402
from backend.services.documents.vector_store_service import index_document_chunks  # noqa: E402
from eval.golden_dataset import RETRIEVAL_CASES, RetrievalCase  # noqa: E402

DOCUMENTS_DIR = Path("seed-data/documents")
COLLECTION = "eval_retrieval"
EMBED_BATCH = 16


def _index_seed_documents() -> dict[str, list[str]]:
    """Index every seed document; return {title: [chunk text, ...]} for ground-truth checks."""
    settings.qdrant_collection = COLLECTION
    client = get_qdrant_client()
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)

    corpus: dict[str, list[str]] = {}
    document_id = 0
    for visibility in ("internal", "public"):
        for path in sorted((DOCUMENTS_DIR / visibility).glob("*.docx")):
            document_id += 1
            chunks = chunk_sections(parse_document(path.name, path.read_bytes()))
            texts = [chunk.text for chunk in chunks]
            # The same function production embeds with: with the header on, each chunk is
            # embedded (dense and BM25) as "<document title>\n\n<text>" but stored as `text`.
            embedded = texts_for_embedding(SimpleNamespace(title=path.stem, subdivision_names=None), chunks)  # type: ignore[arg-type]
            vectors: list[list[float]] = []
            for start in range(0, len(embedded), EMBED_BATCH):
                vectors += embeddings.embed_documents(embedded[start : start + EMBED_BATCH], title=path.stem)
            index_document_chunks(
                document_id=document_id,
                title=path.stem,
                project_id=None,
                visibility=visibility,
                chunks=chunks,
                vectors=vectors,
                sparse_vectors=embed_documents_sparse(embedded),
                review_status="approved",
                # Chunks filed under "other" are excluded from retrieval, so a real category
                # is required; pricing sheets are price lists, the rest are project overviews.
                category="price_list" if visibility == "internal" else "subdivision_info",
            )
            corpus[path.stem] = texts
    return corpus


def _matches(hit: dict, doc: str, text: str) -> bool:
    return doc in hit["title"] and text in hit["content"]


def _is_relevant(case: RetrievalCase, hit: dict) -> bool:
    return any(_matches(hit, doc, text) for doc, text in case.evidence)


def _covered(case: RetrievalCase, hits: list[dict]) -> int:
    """How many of the case's evidence pairs appear somewhere in `hits`."""
    return sum(1 for doc, text in case.evidence if any(_matches(hit, doc, text) for hit in hits))


def _is_complete(case: RetrievalCase, hits: list[dict]) -> bool:
    """Everything needed to answer is in `hits`: all pairs, or one for an "any" case."""
    covered = _covered(case, hits)
    return covered >= 1 if case.evidence_mode == "any" else covered == len(case.evidence)


def _query_of(case: RetrievalCase) -> str:
    """The string retrieved with: the question, folded with chat history as production does."""
    history = [{"sender": sender, "content": content} for sender, content in case.history]
    return _retrieval_query(case.query, history or None)


def _check_ground_truth(corpus: dict[str, list[str]]) -> None:
    missing = [
        f"{case.case_id} ({doc!r}: {text!r})"
        for case in RETRIEVAL_CASES
        for doc, text in case.evidence
        if not any(doc in title and any(text in chunk for chunk in texts) for title, texts in corpus.items())
    ]
    if missing:
        raise SystemExit("No indexed chunk is relevant to: " + "; ".join(missing) + " — fix golden_dataset.py")


def _auc(positive: list[float], negative: list[float]) -> float | None:
    """P(an answerable question's top-1 score beats an unanswerable one's): 1.0 = fully separable."""
    if not positive or not negative:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in positive for n in negative)
    return round(wins / (len(positive) * len(negative)), 3)


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))]


# Minimum MRR gain over hybrid for a reranker to count as "clear", and the share of the chat
# latency budget one retrieval may use (the LLM call and verifier need the rest).
MIN_MRR_GAIN = 0.05
RETRIEVAL_BUDGET_SHARE = 0.5


@dataclass(frozen=True)
class ConfigSpec:
    name: str
    hybrid: bool
    rerank_provider: str | None = None
    repeats: int = 3
    min_interval_s: float = 0.0  # spacing between calls, for rate-limited providers
    # Query-embedding seconds to add per question when the vectors were embedded in an earlier phase.
    embed_seconds: dict[str, float] | None = None


_rerank_steps: list[dict] = []


def _spy_on_rerank_trace() -> None:
    """Record every `rerank` trace step, to tell a real rerank from a silent fallback."""
    original = tracing.step

    def _spy(name: str, **fields) -> None:
        if name == "rerank":
            _rerank_steps.append(fields)
        original(name, **fields)

    tracing.step = _spy


def _run_config(spec: ConfigSpec, *, top_k: int) -> dict:
    settings.hybrid_search_enabled = spec.hybrid
    settings.rerank_enabled = spec.rerank_provider is not None
    if spec.rerank_provider:
        settings.rerank_provider = spec.rerank_provider  # type: ignore[assignment]

    ranks: dict[str, int] = {}
    complete: dict[str, bool] = {}
    top1: dict[str, float] = {}
    latencies: list[float] = []
    fallbacks = 0
    last_call = 0.0

    for case in RETRIEVAL_CASES:
        for repeat in range(spec.repeats):
            wait = spec.min_interval_s - (time.monotonic() - last_call)
            if wait > 0:
                time.sleep(wait)
            # A repeat of the same text would be answered from the query-embedding cache and
            # make the latency look better than a first-time question really is.
            embeddings.clear_query_embedding_cache()
            _rerank_steps.clear()
            last_call = time.monotonic()
            started = time.perf_counter()
            query = _query_of(case)
            hits = rag_service.retrieve(query, DocumentVisibility.INTERNAL, top_k=top_k)
            latencies.append(time.perf_counter() - started + (spec.embed_seconds or {}).get(query, 0.0))
            if spec.rerank_provider and any(step.get("degraded") for step in _rerank_steps):
                fallbacks += 1
            if repeat == 0:
                print(f"  [{spec.name}] {case.case_id}: {latencies[-1]:.2f}s", file=sys.stderr, flush=True)
                top1[case.case_id] = hits[0]["score"] if hits else 0.0
                if case.answerable:
                    ranks[case.case_id] = next((i for i, hit in enumerate(hits, 1) if _is_relevant(case, hit)), 0)
                    complete[case.case_id] = _is_complete(case, hits)

    reciprocal = {case_id: (1 / rank if rank else 0.0) for case_id, rank in ranks.items()}
    answerable = [case for case in RETRIEVAL_CASES if case.answerable]
    by_kind: dict[str, dict] = {}
    for kind in sorted({case.kind for case in answerable}):
        ids = [case.case_id for case in answerable if case.kind == kind]
        by_kind[kind] = {
            "n": len(ids),
            "recall": round(sum(1 for i in ids if ranks[i]) / len(ids), 3),
            "mrr": round(statistics.mean(reciprocal[i] for i in ids), 3),
            "complete": round(sum(1 for i in ids if complete[i]) / len(ids), 3),
        }
    answerable_top1 = [top1[case.case_id] for case in answerable]
    unanswerable_top1 = [top1[case.case_id] for case in RETRIEVAL_CASES if not case.answerable]

    return {
        "config": spec.name,
        "measured": True,
        "rerank_provider": spec.rerank_provider,
        f"recall@{top_k}": round(sum(1 for r in ranks.values() if r) / len(ranks), 3),
        "mrr": round(statistics.mean(reciprocal.values()), 3),
        f"complete@{top_k}": round(sum(complete.values()) / len(complete), 3),
        "by_kind": by_kind,
        "top1_score": {
            "answerable_mean": round(statistics.mean(answerable_top1), 3),
            "unanswerable_mean": round(statistics.mean(unanswerable_top1), 3) if unanswerable_top1 else None,
            "separation_auc": _auc(answerable_top1, unanswerable_top1),
        },
        "top1_by_case": {case_id: round(score, 3) for case_id, score in top1.items()},
        "complete": complete,
        "latency_p50_s": round(statistics.median(latencies), 3),
        "latency_p95_s": round(_percentile(latencies, 95), 3),
        "latency_samples": len(latencies),
        "fallbacks": fallbacks,
        "ranks": ranks,
        "misses": [case_id for case_id, rank in ranks.items() if not rank],
    }


CACHE_DIR = Path("eval/results/.cache")
PHASE1_FILE = "phase1.json"


def _embed_queries() -> dict[str, dict]:
    """Embed every question once, timing it, so a later phase can run without the embeddings server."""
    vectors: dict[str, dict] = {}
    for case in RETRIEVAL_CASES:
        query = _query_of(case)
        embeddings.clear_query_embedding_cache()
        started = time.perf_counter()
        vector = embeddings.embed_query(query)
        vectors[query] = {"vector": vector, "seconds": time.perf_counter() - started}
    return vectors


def _local_reranker_up() -> bool:
    try:
        return httpx.get(settings.rerank_base_url.rstrip("/") + "/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


def _verdict(result: dict, baseline: dict, *, top_k: int) -> str:
    """Keep / drop line for one reranker against hybrid, per the rule in the module docstring."""
    gain = result["mrr"] - baseline["mrr"]
    recall_gain = result[f"recall@{top_k}"] - baseline[f"recall@{top_k}"]
    budget = settings.chat_latency_budget_seconds * RETRIEVAL_BUDGET_SHARE
    summary = f"MRR {gain:+.3f}, recall@{top_k} {recall_gain:+.3f}, p95 {result['latency_p95_s']:.2f}s"
    if result["fallbacks"]:
        return (
            f"INCONCLUSIVE - {result['fallbacks']} of {result['latency_samples']} calls fell back to the "
            f"heuristic, so the scores mix reranked and un-reranked results ({summary})."
        )
    if gain < MIN_MRR_GAIN:
        return f"DROP - the MRR gain is below the +{MIN_MRR_GAIN:.2f} bar for a clear improvement ({summary})."
    if result["latency_p95_s"] > budget:
        return (
            f"TOO SLOW - clear gain, but p95 {result['latency_p95_s']:.2f}s exceeds "
            f"{budget:.1f}s, the {RETRIEVAL_BUDGET_SHARE:.0%} of the {settings.chat_latency_budget_seconds}s "
            f"chat budget that retrieval may use ({summary})."
        )
    return f"KEEP - clear gain and p95 within {budget:.1f}s ({summary})."


def _render_markdown(results: list[dict], *, top_k: int, meta: dict) -> str:
    recall = f"recall@{top_k}"
    measured = [r for r in results if r["measured"]]
    baseline = next((r for r in measured if r["config"].startswith("hybrid") and not r["rerank_provider"]), None)
    budget = settings.chat_latency_budget_seconds

    lines = [
        "# Retrieval eval - dense vs hybrid vs hybrid + rerank",
        "",
        f"Run: {meta['when']} | {meta['cases']} questions ({meta['unanswerable']} unanswerable) | "
        f"{meta['chunks']} chunks from {meta['documents']} seed documents | embedding `{meta['embedding']}` | "
        f"top_k={top_k} | title header on every chunk: **{'on' if meta['header'] else 'off'}**",
        "",
        "## Results",
        "",
        f"| Config | {recall} | complete@{top_k} | MRR | p50 (s) | p95 (s) | Calls | Fell back |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        if not r["measured"]:
            lines.append(f"| {r['config']} | n/a | n/a | n/a | n/a | n/a | - | not measured: {r['reason']} |")
            continue
        fell_back = r["fallbacks"] if r["rerank_provider"] else "-"
        lines.append(
            f"| {r['config']} | {r[recall]:.3f} | {r[f'complete@{top_k}']:.3f} | {r['mrr']:.3f} | "
            f"{r['latency_p50_s']:.3f} | "
            f"{r['latency_p95_s']:.3f} | {r['latency_samples']} | {fell_back} |"
        )

    if baseline:
        lines += ["", "## Verdict on rerank", ""]
        reranked = [r for r in measured if r["rerank_provider"]]
        if not reranked:
            lines.append("No reranker was measured, so there is nothing to keep or drop yet.")
        for r in reranked:
            lines.append(f"- **{r['config']}**: {_verdict(r, baseline, top_k=top_k)}")
        lines += [
            "",
            f"Rule: keep a reranker only if MRR rises by at least {MIN_MRR_GAIN:.2f} over hybrid, no call "
            f"falls back to the heuristic, and p95 retrieval time is at most "
            f"{RETRIEVAL_BUDGET_SHARE:.0%} of `chat_latency_budget_seconds` ({budget}s), leaving the rest "
            "for the LLM and verifier.",
        ]

    kinds = sorted({k for r in measured for k in r["by_kind"]})
    if kinds:
        sizes = next(iter(measured))["by_kind"]
        lines += [
            "",
            "## By question kind (recall@k / complete@k / MRR)",
            "",
            "`complete` needs every passage the answer depends on (both sides of a comparison, both steps of "
            "a chain; one row for a price range). For single-passage kinds it equals recall.",
            "",
            "| Config | " + " | ".join(f"{k} (n={sizes[k]['n']})" for k in kinds) + " |",
            "| --- |" + " --- |" * len(kinds),
        ]
        for r in measured:
            cells = [
                f"{r['by_kind'][k]['recall']:.2f} / {r['by_kind'][k]['complete']:.2f} / {r['by_kind'][k]['mrr']:.2f}"
                for k in kinds
            ]
            lines.append(f"| {r['config']} | " + " | ".join(cells) + " |")

    scored = [r for r in measured if r.get("top1_score", {}).get("unanswerable_mean") is not None]
    if scored:
        lines += [
            "",
            "## Unanswerable questions: can the score tell?",
            "",
            "Mean score of the top hit for questions that have an answer vs. ones that have none, and the "
            "chance that an answerable question's top score beats an unanswerable one's (AUC; 0.5 = no "
            "signal, 1.0 = a threshold separates them). The score is the reranker's when rerank is on, "
            "otherwise the fused retrieval score, so only rows with the same scale are comparable.",
            "",
            "| Config | answerable top-1 | unanswerable top-1 | AUC |",
            "| --- | --- | --- | --- |",
        ]
        for r in scored:
            t = r["top1_score"]
            lines.append(
                f"| {r['config']} | {t['answerable_mean']:.3f} | {t['unanswerable_mean']:.3f} | "
                f"{t['separation_auc']:.3f} |"
            )

    lines += [
        "",
        "## Rank of the first relevant chunk, per question",
        "",
        f"`-` means no relevant chunk in the top {top_k}. Rank 1 is best. A trailing `*` marks a case whose "
        "evidence is incomplete (a comparison missing one side, a chain missing one step). Unanswerable "
        "questions show the top hit's score instead of a rank.",
        "",
        "| Question | Kind | " + " | ".join(r["config"] for r in measured) + " |",
        "| --- | --- |" + " --- |" * len(measured),
    ]
    for case in RETRIEVAL_CASES:
        cells = []
        for r in measured:
            if not case.answerable:
                cells.append(f"score {r['top1_by_case'][case.case_id]:.3f}")
                continue
            cell = str(r["ranks"][case.case_id] or "-")
            cells.append(cell if r["complete"][case.case_id] else cell + "*")
        lines.append(f"| {case.case_id} | {case.kind} | " + " | ".join(cells) + " |")

    lines += [
        "",
        "## Method and caveats",
        "",
        "- Corpus: every `.docx` in `seed-data/documents/internal` and `public` (the conflict demo is left "
        "out), parsed and chunked with the production chunker, indexed into a throw-away Qdrant collection "
        "with both dense and BM25 vectors, embedded through the production `texts_for_embedding` (so the "
        "title header is on or off exactly as in the header flag above). Questions are never scoped to a "
        "project, which is the worst case: production scopes a question that names exactly one project, "
        "so these numbers understate it for single-project questions and match it for comparisons, "
        "no-name questions and price ranges. Follow-ups are retrieved with the chat history folded in by "
        "`agent_pipeline._retrieval_query`.",
        "- A returned chunk is relevant when its document title contains an evidence pair's document and its "
        "text contains the pair's phrase (`eval/golden_dataset.py::RETRIEVAL_CASES`). Rank counts the first "
        "relevant chunk among the chunks `retrieve` returns; unanswerable questions are left out of "
        "recall and MRR.",
        f"- Latency is one `retrieve` call: query embedding, Qdrant and rerank, without the LLM. The chat "
        f"budget is {budget}s end to end. Query-embedding cache is cleared before each call. p95 over "
        "few samples is close to the maximum.",
        *(
            [
                "- The local reranker was measured in a second phase with the embeddings server stopped: its "
                "retrieval used query vectors stored in phase 1, and each latency includes that question's "
                "stored embedding time, so it is comparable with the other rows."
            ]
            if meta.get("phase2")
            else []
        ),
        "- A call that fell back to the heuristic (provider timeout, rate limit, server down) is counted in "
        "`Fell back`; any non-zero count makes that row's scores unreliable.",
        f"- Small sample ({meta['cases']} questions, {meta['chunks']} chunks): differences of one or two "
        "questions are within noise; treat the table as a regression check, not a benchmark.",
        "",
        "Reproduce: see `scripts/eval_retrieval.py` (needs Qdrant, the embeddings service, and for the rerank "
        "rows `COHERE_API_KEY` and/or `docker compose --profile reranker up -d reranker`).",
        "",
    ]
    return "\n".join(lines)


def _local_spec(args: argparse.Namespace, embed_seconds: dict[str, float] | None) -> ConfigSpec:
    return ConfigSpec(
        LOCAL_NAME,
        hybrid=True,
        rerank_provider="local",
        repeats=args.repeats,
        embed_seconds=embed_seconds,
    )


LOCAL_NAME = "hybrid + local bge-reranker-v2-m3"
COHERE_NAME = "hybrid + Cohere rerank"


def _phase_one_results(args: argparse.Namespace) -> list[dict]:
    specs: list[ConfigSpec | dict] = [
        ConfigSpec("dense only", hybrid=False, repeats=args.repeats),
        ConfigSpec("hybrid (dense + BM25, RRF)", hybrid=True, repeats=args.repeats),
    ]
    if settings.cohere_api_key:
        specs.append(
            ConfigSpec(
                COHERE_NAME,
                hybrid=True,
                rerank_provider="cohere",
                repeats=args.cohere_repeats,
                min_interval_s=args.cohere_interval,
            )
        )
    else:
        specs.append({"config": COHERE_NAME, "measured": False, "reason": "COHERE_API_KEY is empty"})
    return [spec if isinstance(spec, dict) else _run_config(spec, top_k=args.top_k) for spec in specs]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--phase", choices=("all", "1", "2", "index"), default="all")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=3, help="runs per question, for latency percentiles")
    parser.add_argument(
        "--cohere-repeats", type=int, default=1, help="runs per question for Cohere (rate limited, so fewer)"
    )
    parser.add_argument(
        "--cohere-interval",
        type=float,
        default=0.0,
        help="seconds between Cohere calls; a trial key allows 10 calls per minute, so use 6.5",
    )
    parser.add_argument(
        "--rerank-timeout",
        type=float,
        default=None,
        help="timeout (s) for the local reranker; the setting is capped at 60s, but a CPU server can need "
        "longer to be measured at all",
    )
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    parser.add_argument(
        "--no-header",
        action="store_true",
        help="embed chunks without the document-title header, to reproduce the earlier baseline",
    )
    args = parser.parse_args()
    settings.chunk_context_header_enabled = not args.no_header
    if args.rerank_timeout is not None:
        settings.rerank_local_timeout_seconds = args.rerank_timeout

    _spy_on_rerank_trace()
    client = get_qdrant_client()

    if args.phase == "2":
        cached = json.loads((CACHE_DIR / PHASE1_FILE).read_text(encoding="utf-8"))
        settings.qdrant_collection = COLLECTION
        if not client.collection_exists(COLLECTION):
            raise SystemExit("Run --phase 1 first: the kept index is gone.")
        if not _local_reranker_up():
            raise SystemExit(f"No reranker server at {settings.rerank_base_url}")
        stored = cached["query_vectors"]
        # The embeddings server is not running in this phase: serve the stored vectors.
        rag_service.embed_query = lambda query: stored[query]["vector"]
        embed_seconds = {query: item["seconds"] for query, item in stored.items()}
        # Not deleted on failure: a run that dies half way (or is cut off) must not cost the
        # index, which needs the embeddings server to rebuild.
        # Phase 1 left a "not measured" placeholder for the local reranker; this run replaces it.
        earlier = [r for r in cached["results"] if r["config"] != LOCAL_NAME]
        results = [*earlier, _run_config(_local_spec(args, embed_seconds), top_k=args.top_k)]
        client.delete_collection(COLLECTION)
        meta = {**cached["meta"], "phase2": True}
    elif args.phase == "index":
        _check_ground_truth(_index_seed_documents())
        print("Index rebuilt; its query vectors and phase 1 results are untouched.")
        return 0
    else:
        corpus = _index_seed_documents()
        _check_ground_truth(corpus)
        query_vectors = _embed_queries() if args.phase == "1" else None
        try:
            results = _phase_one_results(args)
            if args.phase == "all":
                if _local_reranker_up():
                    results.append(_run_config(_local_spec(args, None), top_k=args.top_k))
                else:
                    results.append(
                        {
                            "config": LOCAL_NAME,
                            "measured": False,
                            "reason": f"no reranker server at {settings.rerank_base_url}",
                        }
                    )
            else:
                results.append({"config": LOCAL_NAME, "measured": False, "reason": "phase 2 has not been run yet"})
        except BaseException:
            client.delete_collection(COLLECTION)
            raise
        meta = {
            "when": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "cases": len(RETRIEVAL_CASES),
            "unanswerable": sum(1 for case in RETRIEVAL_CASES if not case.answerable),
            "header": settings.chunk_context_header_enabled,
            "chunks": sum(len(texts) for texts in corpus.values()),
            "documents": len(corpus),
            "embedding": f"{settings.embedding_provider}:{settings.embedding_model}",
            "phase2": False,
        }
        if args.phase == "all":
            client.delete_collection(COLLECTION)
        else:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            (CACHE_DIR / PHASE1_FILE).write_text(
                json.dumps({"meta": meta, "results": results, "query_vectors": query_vectors}, ensure_ascii=False),
                encoding="utf-8",
            )

    args.out.mkdir(parents=True, exist_ok=True)
    markdown = _render_markdown(results, top_k=args.top_k, meta=meta)
    (args.out / "retrieval_eval.md").write_text(markdown, encoding="utf-8")
    (args.out / "retrieval_eval.json").write_text(
        json.dumps({"meta": meta, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
