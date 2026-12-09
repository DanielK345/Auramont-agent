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

The hybrid + rerank column needs a Cohere key; without one it is reported as not measured
rather than silently falling back to the heuristic (which would just repeat "hybrid").

Usage (embedding provider and Qdrant must be reachable; see docs/DEVELOPMENT.md):
    python scripts/eval_retrieval.py
    python scripts/eval_retrieval.py --top-k 5 --repeats 3 --out eval/results
"""

import argparse
import json
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.core import embeddings  # noqa: E402
from backend.core.config import settings  # noqa: E402
from backend.core.enums import DocumentVisibility  # noqa: E402
from backend.core.qdrant_client import get_qdrant_client  # noqa: E402
from backend.core.sparse_embedding import embed_documents_sparse  # noqa: E402
from backend.services.chat import rag_service  # noqa: E402
from backend.services.documents.chunking_service import chunk_sections  # noqa: E402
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
            vectors: list[list[float]] = []
            for start in range(0, len(texts), EMBED_BATCH):
                vectors += embeddings.embed_documents(texts[start : start + EMBED_BATCH], title=path.stem)
            index_document_chunks(
                document_id=document_id,
                title=path.stem,
                project_id=None,
                visibility=visibility,
                chunks=chunks,
                vectors=vectors,
                sparse_vectors=embed_documents_sparse(texts),
                review_status="approved",
                # Chunks filed under "other" are excluded from retrieval, so a real category
                # is required; pricing sheets are price lists, the rest are project overviews.
                category="price_list" if visibility == "internal" else "subdivision_info",
            )
            corpus[path.stem] = texts
    return corpus


def _is_relevant(case: RetrievalCase, hit: dict) -> bool:
    return case.relevant_doc in hit["title"] and case.relevant_text in hit["content"]


def _check_ground_truth(corpus: dict[str, list[str]]) -> None:
    missing = [
        case.case_id
        for case in RETRIEVAL_CASES
        if not any(
            case.relevant_doc in title and any(case.relevant_text in text for text in texts)
            for title, texts in corpus.items()
        )
    ]
    if missing:
        raise SystemExit(f"No indexed chunk is relevant to: {', '.join(missing)} — fix golden_dataset.py")


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))]


def _run_config(name: str, *, hybrid: bool, rerank: bool, top_k: int, repeats: int) -> dict:
    settings.hybrid_search_enabled = hybrid
    settings.rerank_enabled = rerank

    reciprocal_ranks: list[float] = []
    by_kind: dict[str, list[float]] = {}
    misses: list[str] = []
    latencies: list[float] = []

    for case in RETRIEVAL_CASES:
        rank = 0
        for repeat in range(repeats):
            # A repeat of the same text would be answered from the query-embedding cache and
            # make the latency look better than a first-time question really is.
            embeddings.clear_query_embedding_cache()
            started = time.perf_counter()
            hits = rag_service.retrieve(case.query, DocumentVisibility.INTERNAL, top_k=top_k)
            latencies.append(time.perf_counter() - started)
            if repeat == 0:
                rank = next((i for i, hit in enumerate(hits, 1) if _is_relevant(case, hit)), 0)
        reciprocal_ranks.append(1 / rank if rank else 0.0)
        by_kind.setdefault(case.kind, []).append(1 / rank if rank else 0.0)
        if not rank:
            misses.append(case.case_id)

    return {
        "config": name,
        "measured": True,
        f"recall@{top_k}": round(sum(1 for r in reciprocal_ranks if r) / len(reciprocal_ranks), 3),
        "mrr": round(statistics.mean(reciprocal_ranks), 3),
        "mrr_by_kind": {kind: round(statistics.mean(v), 3) for kind, v in sorted(by_kind.items())},
        "latency_p50_s": round(statistics.median(latencies), 3),
        "latency_p95_s": round(_percentile(latencies, 95), 3),
        "misses": misses,
    }


def _render_markdown(results: list[dict], *, top_k: int, meta: dict) -> str:
    recall = f"recall@{top_k}"
    lines = [
        "# Retrieval eval — dense vs hybrid vs hybrid + rerank",
        "",
        f"Run: {meta['when']} · {meta['cases']} questions · {meta['chunks']} chunks from "
        f"{meta['documents']} seed documents · embedding `{meta['embedding']}` · top_k={top_k}",
        "",
        f"| Config | {recall} | MRR | p50 (s) | p95 (s) | Missed |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        if not r["measured"]:
            lines.append(f"| {r['config']} | n/a | n/a | n/a | n/a | not measured: {r['reason']} |")
            continue
        missed = ", ".join(r["misses"]) or "-"
        lines.append(
            f"| {r['config']} | {r[recall]:.3f} | {r['mrr']:.3f} | {r['latency_p50_s']:.3f} | "
            f"{r['latency_p95_s']:.3f} | {missed} |"
        )
    kinds = sorted({k for r in results if r["measured"] for k in r["mrr_by_kind"]})
    if kinds:
        lines += ["", "MRR by question kind:", "", "| Config | " + " | ".join(kinds) + " |"]
        lines.append("| --- |" + " --- |" * len(kinds))
        for r in results:
            if r["measured"]:
                lines.append(f"| {r['config']} | " + " | ".join(f"{r['mrr_by_kind'][k]:.3f}" for k in kinds) + " |")
    lines += [
        "",
        f"Latency is one `retrieve` call (query embedding + Qdrant + rerank), without the LLM; "
        f"the chat budget is {settings.chat_latency_budget_seconds}s end to end.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=3, help="runs per question, for latency percentiles")
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    args = parser.parse_args()

    corpus = _index_seed_documents()
    _check_ground_truth(corpus)
    try:
        results = [
            _run_config("dense only", hybrid=False, rerank=False, top_k=args.top_k, repeats=args.repeats),
            _run_config(
                "hybrid (dense + BM25, RRF)", hybrid=True, rerank=False, top_k=args.top_k, repeats=args.repeats
            ),
        ]
        if settings.cohere_api_key:
            results.append(
                _run_config("hybrid + rerank", hybrid=True, rerank=True, top_k=args.top_k, repeats=args.repeats)
            )
        else:
            results.append({"config": "hybrid + rerank", "measured": False, "reason": "COHERE_API_KEY is empty"})
    finally:
        get_qdrant_client().delete_collection(COLLECTION)

    meta = {
        "when": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "cases": len(RETRIEVAL_CASES),
        "chunks": sum(len(texts) for texts in corpus.values()),
        "documents": len(corpus),
        "embedding": f"{settings.embedding_provider}:{settings.embedding_model}",
    }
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
