"""Retrieval experiments: does chunk size, or a title header on every chunk, move recall and MRR?

Reuses the golden questions and the relevance rule of `scripts/eval_retrieval.py`, but
re-chunks the seed documents several ways, indexes each variant into its own throw-away
collection and scores dense-only and hybrid retrieval (no reranker, so it needs only Qdrant
and the embeddings server). Each variant is scored two ways:

- unscoped: the question is searched across all 17 projects, as in the main eval;
- scoped: retrieval is limited to the project the question names, which is what the chat
  pipeline does once `scope_resolve` has recognised a project name.

Variants:
  size     chunk_chars / overlap, from the production default 3200/400 down to 400/50;
  +title   every chunk is prefixed with its document's title line, so a chunk from the middle
           of a document still says which project and document it belongs to.

Usage (same container and env as docs/EVAL.md, embeddings server up):
    python scripts/eval_retrieval_experiments.py [--only NAME ...] [--debug NAME]
"""

import argparse
import dataclasses
import json
import statistics
import sys
import time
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
EMBED_BATCH = 16
VARIANTS = {
    "3200/400 (current)": (3200, 400, False),
    "1600/200": (1600, 200, False),
    "800/100": (800, 100, False),
    "400/50": (400, 50, False),
    "3200/400 +title": (3200, 400, True),
    "1600/200 +title": (1600, 200, True),
    "800/100 +title": (800, 100, True),
}


def _project_of(name: str) -> str:
    """Project key from a document stem or a case's `relevant_doc` ('The_Beverly_Bang_gia' -> 'The_Beverly')."""
    for marker in ("_Bang_gia", "_Gioi_thieu"):
        name = name.split(marker)[0]
    return name.rstrip("_")


def _index_variant(collection: str, chunk_chars: int, overlap: int, title_header: bool) -> dict[str, list[str]]:
    settings.qdrant_collection = collection
    client = get_qdrant_client()
    if client.collection_exists(collection):
        client.delete_collection(collection)

    corpus: dict[str, list[str]] = {}
    document_id = 0
    for visibility in ("internal", "public"):
        for path in sorted((DOCUMENTS_DIR / visibility).glob("*.docx")):
            document_id += 1
            sections = parse_document(path.name, path.read_bytes())
            chunks = chunk_sections(sections, chunk_chars=chunk_chars, overlap_chars=overlap)
            if title_header:
                title = next(line.strip() for line in sections[0].text.splitlines() if line.strip())
                chunks = [
                    chunk
                    if chunk.text.startswith(title)
                    else dataclasses.replace(chunk, text=f"{title}\n\n{chunk.text}")
                    for chunk in chunks
                ]
            texts = [chunk.text for chunk in chunks]
            vectors: list[list[float]] = []
            for start in range(0, len(texts), EMBED_BATCH):
                vectors += embeddings.embed_documents(texts[start : start + EMBED_BATCH], title=path.stem)
            index_document_chunks(
                document_id=document_id,
                title=path.stem,
                project_id=_project_of(path.stem),
                visibility=visibility,
                chunks=chunks,
                vectors=vectors,
                sparse_vectors=embed_documents_sparse(texts),
                review_status="approved",
                category="price_list" if visibility == "internal" else "subdivision_info",
            )
            corpus[path.stem] = texts
    return corpus


def _is_relevant(case: RetrievalCase, hit: dict) -> bool:
    return case.relevant_doc in hit["title"] and case.relevant_text in hit["content"]


def _score(hybrid: bool, scoped: bool, top_k: int) -> dict:
    settings.hybrid_search_enabled = hybrid
    settings.rerank_enabled = False
    ranks: dict[str, int] = {}
    latencies: list[float] = []
    for case in RETRIEVAL_CASES:
        embeddings.clear_query_embedding_cache()
        started = time.perf_counter()
        hits = rag_service.retrieve(
            case.query,
            DocumentVisibility.INTERNAL,
            top_k=top_k,
            project_ids=[_project_of(case.relevant_doc)] if scoped else None,
        )
        latencies.append(time.perf_counter() - started)
        ranks[case.case_id] = next((i for i, hit in enumerate(hits, 1) if _is_relevant(case, hit)), 0)
    return {
        "ranks": ranks,
        "p50": statistics.median(latencies),
        "hits_debug": None,
    }


def _metrics(ranks: dict[str, int], k: int) -> dict:
    inside = {c: (r if 0 < r <= k else 0) for c, r in ranks.items()}
    return {
        f"recall@{k}": round(sum(1 for r in inside.values() if r) / len(inside), 3),
        "mrr": round(statistics.mean((1 / r if r else 0.0) for r in inside.values()), 3),
    }


def _debug(collection: str, mode_hybrid: bool) -> None:
    settings.qdrant_collection = collection
    settings.hybrid_search_enabled = mode_hybrid
    settings.rerank_enabled = False
    for case in RETRIEVAL_CASES:
        embeddings.clear_query_embedding_cache()
        hits = rag_service.retrieve(case.query, DocumentVisibility.INTERNAL, top_k=5)
        rank = next((i for i, h in enumerate(hits, 1) if _is_relevant(case, h)), 0)
        if rank == 1:
            continue
        print(
            f"\n--- {case.case_id} (rank {rank or 'miss'}): {case.query}\n    wants: {case.relevant_doc} / {case.relevant_text!r}"
        )
        for i, hit in enumerate(hits, 1):
            mark = "*" if _is_relevant(case, hit) else " "
            print(f"   {mark}{i}. {hit['title'][:44]:44} {hit['content'][:70].replace(chr(10), ' ')!r}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", help="variant names to run")
    parser.add_argument("--debug", help="print top-5 of the failing questions for this variant (hybrid)")
    parser.add_argument("--keep", action="store_true", help="keep the collections")
    args = parser.parse_args()

    rows = []
    for name, (size, overlap, header) in VARIANTS.items():
        if args.only and name not in args.only:
            continue
        collection = "eval_exp_" + "".join(c if c.isalnum() else "_" for c in name)
        started = time.perf_counter()
        corpus = _index_variant(collection, size, overlap, header)
        chunk_count = sum(len(t) for t in corpus.values())
        mean_chars = statistics.mean(len(t) for texts in corpus.values() for t in texts)
        unreachable = [
            c.case_id
            for c in RETRIEVAL_CASES
            if not any(
                c.relevant_doc in title and any(c.relevant_text in t for t in texts) for title, texts in corpus.items()
            )
        ]
        print(
            f"[{name}] indexed {chunk_count} chunks (mean {mean_chars:.0f} chars) in {time.perf_counter() - started:.0f}s; "
            f"{len(unreachable)} questions have no chunk containing the answer phrase",
            file=sys.stderr,
            flush=True,
        )
        row = {"variant": name, "chunks": chunk_count, "mean_chars": round(mean_chars), "unreachable": unreachable}
        for mode, hybrid in (("dense", False), ("hybrid", True)):
            for scope_name, scoped in (("open", False), ("scoped", True)):
                five = _score(hybrid, scoped, 5)
                ten = _score(hybrid, scoped, 10)
                row[f"{mode}/{scope_name}"] = {
                    **_metrics(five["ranks"], 5),
                    "recall@10": _metrics(ten["ranks"], 10)["recall@10"],
                    "ranks": five["ranks"],
                }
        rows.append(row)
        if args.debug == name:
            _debug(collection, True)
        if not args.keep:
            get_qdrant_client().delete_collection(collection)

    print(
        "\n| Variant | Chunks | Mean chars | "
        + " | ".join(f"{m}/{s} R@5 / MRR / R@10" for m in ("dense", "hybrid") for s in ("open", "scoped"))
        + " |"
    )
    print("| --- | --- | --- |" + " --- |" * 4)
    for r in rows:
        cells = []
        for m in ("dense", "hybrid"):
            for s in ("open", "scoped"):
                x = r[f"{m}/{s}"]
                cells.append(f"{x['recall@5']:.2f} / {x['mrr']:.3f} / {x['recall@10']:.2f}")
        print(f"| {r['variant']} | {r['chunks']} | {r['mean_chars']} | " + " | ".join(cells) + " |")
    out = Path("eval/results/.cache/experiments.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
