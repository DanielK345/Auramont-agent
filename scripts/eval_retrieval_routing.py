"""Which retrieval strategy per question: title header, project filter, Cohere, decomposition?

`docs/EVAL.md` showed two things that pull in opposite directions on the 82 questions:

- a document-title header on every chunk lifts questions that name a project but hurts ones
  that do not (the repeated title is noise);
- Cohere rerank lifts questions without a project name, price ranges and two-step questions,
  but pushes down questions whose answer is one short table row.

This script measures strategies that combine them by *routing on what the question names*:
a question that names a project can be answered by a metadata filter (`project_id`) instead
of a header, and Cohere may only be needed when no project is named. It also tries query
decomposition for questions that need two passages.

Every strategy is hybrid (dense + BM25), top_k = 5, over the same two indexes (with and
without the header, both carrying `project_id`). Project names are resolved the way
`agent_pipeline._scope_resolve` does (diacritics folded, then the chat history for a
follow-up), against the aliases in `PROJECT_ALIASES`.

Strategies:
  open        no filter                          (what `eval_retrieval.py` measures)
  scoped      filter only when exactly one project is named   (production today)
  scoped+multi  filter on every named project (`project_ids` + MatchAny)
  split       as scoped+multi, but retrieve each named project separately and interleave,
              so a comparison cannot be dominated by one side
  + Cohere    rerank, either on every question or only when no project is named
  decompose   an LLM splits a question with no project name into steps (parallel) or into
              dependent hops, where hop 2 is filtered to the project hop 1 found

Usage (embeddings, Qdrant and GEMINI_API_KEY reachable; see docs/EVAL.md):
    python scripts/eval_retrieval_routing.py --build          # (re)build both indexes
    python scripts/eval_retrieval_routing.py                  # strategies without Cohere or LLM
    python scripts/eval_retrieval_routing.py --decompose      # + query decomposition (Gemini)
    python scripts/eval_retrieval_routing.py --cohere-scoped  # + Cohere on filtered questions
"""

import argparse
import json
import re
import statistics
import sys
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel  # noqa: E402

from backend.core import embeddings, gemini_client  # noqa: E402
from backend.core.config import settings  # noqa: E402
from backend.core.enums import DocumentVisibility  # noqa: E402
from backend.core.qdrant_client import get_qdrant_client  # noqa: E402
from backend.core.sparse_embedding import embed_documents_sparse  # noqa: E402
from backend.services.chat import rag_service  # noqa: E402
from backend.services.documents.chunking_service import chunk_sections  # noqa: E402
from backend.services.documents.ingestion_service import texts_for_embedding  # noqa: E402
from backend.services.documents.parser_service import parse_document  # noqa: E402
from backend.services.documents.vector_store_service import index_document_chunks  # noqa: E402
from backend.utils.text import fold_for_matching  # noqa: E402
from eval.golden_dataset import RETRIEVAL_CASES, RetrievalCase  # noqa: E402
from scripts import eval_retrieval as ev  # noqa: E402

PLAIN = "eval_route_plain"
HEADER = "eval_route_header"
TOP_K = 5
CACHE = Path("eval/results/.cache")
DOCUMENTS_DIR = Path("seed-data/documents")
EMBED_BATCH = 16

# Folded aliases per catalogue project (word-boundary match), as the project catalogue would hold them.
PROJECT_ALIASES: dict[str, tuple[str, ...]] = {
    "Hai_Au": ("hai au",),
    "Ngoc_Trai": ("ngoc trai",),
    "Sao_Bien": ("sao bien",),
    "Shop_thuong_mai_BH9B": ("bh9b",),
    "Shop_thuong_mai_HA08": ("ha08",),
    "Shop_thuong_mai_SB11A": ("sb11a",),
    "Shop_thuong_mai_SH09": ("sh09",),
    "The_Beverly": ("beverly",),
    "The_London": ("london",),
    "The_Palma": ("palma",),
    "The_Paris": ("paris",),
    "The_Pavilion": ("pavilion",),
    "The_Sapphire": ("sapphire",),
    "The_Senique_Hanoi": ("senique",),
    "The_Zenpark": ("zenpark",),
    "The_Zurich": ("zurich",),
}


def project_of(name: str) -> str:
    """Project id from a document stem or title ('The_Beverly_Bang_gia_va_chinh_sach' -> 'The_Beverly')."""
    for marker in ("_Bang_gia", "_Gioi_thieu"):
        name = name.split(marker)[0]
    return name.rstrip("_")


def named_projects(text: str) -> list[str]:
    """Projects named in `text`, in order of mention."""
    folded = fold_for_matching(text or "")
    found: list[tuple[int, str]] = []
    for project, aliases in PROJECT_ALIASES.items():
        for alias in aliases:
            match = re.search(rf"\b{re.escape(alias)}\b", folded)
            if match:
                found.append((match.start(), project))
                break
    return [project for _, project in sorted(found)]


def resolve_scope(case: RetrievalCase) -> list[str]:
    """Projects to scope to: the question's own, else the last chat turn that named some."""
    ids = named_projects(case.query)
    if ids:
        return ids
    for sender, content in reversed(case.history):
        if sender != "agent":
            ids = named_projects(content)
            if ids:
                return ids
    return []


# --------------------------------------------------------------------------- indexes


def build_indexes() -> None:
    client = get_qdrant_client()
    for collection, header in ((PLAIN, False), (HEADER, True)):
        settings.qdrant_collection = collection
        settings.chunk_context_header_enabled = header
        if client.collection_exists(collection):
            client.delete_collection(collection)
        document_id = 0
        for visibility in ("internal", "public"):
            for path in sorted((DOCUMENTS_DIR / visibility).glob("*.docx")):
                document_id += 1
                chunks = chunk_sections(parse_document(path.name, path.read_bytes()))
                texts = texts_for_embedding(_Doc(path.stem), chunks)  # type: ignore[arg-type]
                vectors: list[list[float]] = []
                for start in range(0, len(texts), EMBED_BATCH):
                    vectors += embeddings.embed_documents(texts[start : start + EMBED_BATCH], title=path.stem)
                index_document_chunks(
                    document_id=document_id,
                    title=path.stem,
                    project_id=project_of(path.stem),
                    visibility=visibility,
                    chunks=chunks,
                    vectors=vectors,
                    sparse_vectors=embed_documents_sparse(texts),
                    review_status="approved",
                    category="price_list" if visibility == "internal" else "subdivision_info",
                )
        print(f"built {collection}", file=sys.stderr, flush=True)


class _Doc:
    def __init__(self, title: str) -> None:
        self.title = title
        self.subdivision_names = None


# --------------------------------------------------------------------------- retrieval


def fetch(collection: str, query: str, ids: list[str] | None, top_k: int = TOP_K) -> list[dict]:
    settings.qdrant_collection = collection
    embeddings.clear_query_embedding_cache()
    return rag_service.retrieve(query, DocumentVisibility.INTERNAL, top_k=top_k, project_ids=ids or None)


def interleave(lists: Iterable[list[dict]], top_k: int = TOP_K) -> list[dict]:
    """Round-robin merge, dropping repeats, so each list contributes its best hits first."""
    pools = [list(hits) for hits in lists]
    merged: list[dict] = []
    seen: set[tuple[str, str]] = set()
    rank = 0
    while len(merged) < top_k and any(rank < len(pool) for pool in pools):
        for pool in pools:
            if rank < len(pool):
                hit = pool[rank]
                key = (hit["title"], hit["content"][:80])
                if key not in seen:
                    seen.add(key)
                    merged.append(hit)
        rank += 1
    return merged[:top_k]


def strategy_hits(name: str, case: RetrievalCase, query: str) -> list[dict]:
    """Retrieve for `case` under strategy `name` (see the module docstring)."""
    scope = resolve_scope(case)
    index = HEADER if name.endswith("header") else PLAIN
    if name.startswith("open"):
        return fetch(index, query, None)
    if name.startswith("scoped+multi"):
        return fetch(index, query, scope)
    if name.startswith("scoped"):
        return fetch(index, query, scope if len(scope) == 1 else None)
    if name.startswith("split"):
        if len(scope) >= 2:
            return interleave(fetch(index, query, [project], 3) for project in scope)
        return fetch(index, query, scope)
    raise ValueError(name)


# --------------------------------------------------------------------------- decomposition


class Step(BaseModel):
    query: str
    depends_on_previous: bool = False


class Plan(BaseModel):
    steps: list[Step]


PLAN_SYSTEM = (
    "Bạn tách câu hỏi của khách về dự án bất động sản thành các bước tra cứu tài liệu. "
    "Nếu câu hỏi chỉ cần một lần tra cứu, trả về đúng 1 bước và giữ nguyên câu hỏi. "
    "Chỉ tách khi cần thông tin ở hai nơi khác nhau, nhất là khi bước sau chỉ tra được sau khi biết "
    "dự án nào được nói ở bước trước (ví dụ: 'dự án có tháp đồng hồ thì ân hạn nợ gốc đến khi nào'). "
    "Bước phụ thuộc: đặt depends_on_previous=true và viết câu hỏi của bước đó KHÔNG nêu tên dự án, "
    "vì hệ thống sẽ gắn dự án tìm được ở bước trước. Mỗi bước là một câu tra cứu ngắn, tự đủ nghĩa. "
    "Tối đa 3 bước. Không bịa tên dự án."
)


def make_plan(query: str, cache: dict[str, dict]) -> tuple[list[Step], float | None]:
    """The LLM's plan for `query` and the seconds it took (None when served from the cache)."""
    if query in cache:
        return [Step(**step) for step in cache[query]["steps"]], None
    started = time.perf_counter()
    try:
        plan = gemini_client.generate_json(query, Plan, PLAN_SYSTEM, temperature=0.0, low_latency=True)
    except Exception as exc:  # quota, network: a missing plan means "one step", as in production
        print(f"  plan failed for {query!r}: {exc}", file=sys.stderr)
        plan = None
    seconds = time.perf_counter() - started
    steps = (plan.steps if plan and plan.steps else [Step(query=query)])[:3]
    cache[query] = {"steps": [step.model_dump() for step in steps], "seconds": seconds}
    return steps, seconds


def decomposed_hits(case: RetrievalCase, query: str, steps: list[Step], mode: str) -> list[dict]:
    """`parallel`: every step retrieved on its own; `hops`: dependent steps filtered to hop 1's project."""
    base_scope = resolve_scope(case)
    if len(steps) < 2 or base_scope:
        # One step, or the question already names its project: nothing to chain.
        return strategy_hits("split · plain", case, query)

    results: list[list[dict]] = []
    found_project: str | None = None
    for index, step in enumerate(steps):
        scope = named_projects(step.query)
        if mode == "hops" and step.depends_on_previous and found_project:
            scope = [found_project]
        hits = fetch(PLAIN, step.query, scope or None)
        results.append(hits)
        if index == 0 and hits:
            found_project = project_of(hits[0]["title"])
    return interleave(results)


# --------------------------------------------------------------------------- scoring


def score(name: str, hits_by_case: dict[str, list[dict]]) -> dict:
    ranks: dict[str, int] = {}
    complete: dict[str, bool] = {}
    for case in RETRIEVAL_CASES:
        if not case.answerable:
            continue
        hits = hits_by_case[case.case_id]
        ranks[case.case_id] = next((i for i, hit in enumerate(hits, 1) if ev._is_relevant(case, hit)), 0)
        complete[case.case_id] = ev._is_complete(case, hits)
    reciprocal = {c: (1 / r if r else 0.0) for c, r in ranks.items()}
    by_kind = {}
    for kind in sorted({c.kind for c in RETRIEVAL_CASES if c.answerable}):
        ids = [c.case_id for c in RETRIEVAL_CASES if c.answerable and c.kind == kind]
        by_kind[kind] = {
            "n": len(ids),
            "recall": round(sum(1 for i in ids if ranks[i]) / len(ids), 3),
            "complete": round(sum(1 for i in ids if complete[i]) / len(ids), 3),
            "mrr": round(statistics.mean(reciprocal[i] for i in ids), 3),
        }
    return {
        "strategy": name,
        f"recall@{TOP_K}": round(sum(1 for r in ranks.values() if r) / len(ranks), 3),
        f"complete@{TOP_K}": round(sum(complete.values()) / len(complete), 3),
        "mrr": round(statistics.mean(reciprocal.values()), 3),
        "by_kind": by_kind,
        "ranks": ranks,
        "complete": complete,
    }


def composite(name: str, named: dict, unnamed: dict, scopes: dict[str, list[str]]) -> dict:
    """Per case, take `named`'s ranks when the question names a project, else `unnamed`'s."""
    ranks, complete = {}, {}
    for case_id in named["ranks"]:
        source = named if scopes[case_id] else unnamed
        ranks[case_id] = source["ranks"][case_id]
        complete[case_id] = source["complete"][case_id]
    reciprocal = {c: (1 / r if r else 0.0) for c, r in ranks.items()}
    by_kind = {}
    for kind in named["by_kind"]:
        ids = [c.case_id for c in RETRIEVAL_CASES if c.answerable and c.kind == kind]
        by_kind[kind] = {
            "n": len(ids),
            "recall": round(sum(1 for i in ids if ranks[i]) / len(ids), 3),
            "complete": round(sum(1 for i in ids if complete[i]) / len(ids), 3),
            "mrr": round(statistics.mean(reciprocal[i] for i in ids), 3),
        }
    return {
        "strategy": name,
        f"recall@{TOP_K}": round(sum(1 for r in ranks.values() if r) / len(ranks), 3),
        f"complete@{TOP_K}": round(sum(complete.values()) / len(complete), 3),
        "mrr": round(statistics.mean(reciprocal.values()), 3),
        "by_kind": by_kind,
        "ranks": ranks,
        "complete": complete,
    }


def stored_cohere(path: Path) -> dict | None:
    """The earlier open-retrieval Cohere run (`eval_retrieval.py`), as a result dict."""
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    run = next((r for r in data["results"] if r["measured"] and r.get("rerank_provider") == "cohere"), None)
    if run is None:
        return None
    return {"ranks": run["ranks"], "complete": run["complete"], "by_kind": run["by_kind"]}


# --------------------------------------------------------------------------- report


def render(results: list[dict], meta: dict) -> str:
    kinds = sorted(results[0]["by_kind"])
    k = TOP_K
    lines = [
        "# Retrieval routing eval - header vs project filter vs Cohere vs decomposition",
        "",
        f"Run: {meta['when']} | {meta['cases']} questions ({meta['answerable']} answerable) | hybrid, top_k={k} | "
        f"{meta['named']} questions name a project, {meta['unnamed']} do not",
        "",
        "## Strategies",
        "",
        f"| Strategy | recall@{k} | complete@{k} | MRR |",
        "| --- | --- | --- | --- |",
    ]
    for r in results:
        lines.append(f"| {r['strategy']} | {r[f'recall@{k}']:.3f} | {r[f'complete@{k}']:.3f} | {r['mrr']:.3f} |")
    lines += ["", "## MRR / complete@k by question kind", "", "| Strategy | " + " | ".join(kinds) + " |"]
    lines.append("| --- |" + " --- |" * len(kinds))
    for r in results:
        cells = [f"{r['by_kind'][kind]['mrr']:.2f} / {r['by_kind'][kind]['complete']:.2f}" for kind in kinds]
        lines.append(f"| {r['strategy']} | " + " | ".join(cells) + " |")
    lines += ["", "n per kind: " + ", ".join(f"{kind} {results[0]['by_kind'][kind]['n']}" for kind in kinds), ""]
    for extra in meta.get("notes", []):
        lines += [extra, ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--build", action="store_true", help="(re)build both indexes first")
    parser.add_argument("--decompose", action="store_true", help="also run LLM query decomposition (needs Gemini)")
    parser.add_argument("--cohere-scoped", action="store_true", help="also rerank filtered questions with Cohere")
    parser.add_argument("--cohere-interval", type=float, default=6.5)
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    args = parser.parse_args()

    settings.hybrid_search_enabled = True
    settings.rerank_enabled = False
    client = get_qdrant_client()
    if args.build or not (client.collection_exists(PLAIN) and client.collection_exists(HEADER)):
        build_indexes()

    scopes = {case.case_id: resolve_scope(case) for case in RETRIEVAL_CASES}
    named = sum(1 for case in RETRIEVAL_CASES if case.answerable and scopes[case.case_id])
    answerable = sum(1 for case in RETRIEVAL_CASES if case.answerable)
    queries = {case.case_id: ev._query_of(case) for case in RETRIEVAL_CASES}

    names = [
        "open · plain",
        "open · header",
        "scoped · plain",
        "scoped · header",
        "scoped+multi · plain",
        "scoped+multi · header",
        "split · plain",
        "split · header",
    ]
    results: list[dict] = []
    for name in names:
        hits = {}
        for case in RETRIEVAL_CASES:
            hits[case.case_id] = strategy_hits(name, case, queries[case.case_id])
        results.append(score(name, hits))
        print(f"done {name}", file=sys.stderr, flush=True)
    by_name = {r["strategy"]: r for r in results}

    notes: list[str] = []
    cohere_open = stored_cohere(args.out / "retrieval_eval_no_header.json")
    if cohere_open:
        results.append(
            composite(
                "split · plain, Cohere only when no project is named", by_name["split · plain"], cohere_open, scopes
            )
        )

    if args.cohere_scoped:
        settings.rerank_enabled = True
        settings.rerank_provider = "cohere"
        settings.cohere_rerank_timeout_seconds = 30
        ev._spy_on_rerank_trace()
        hits = {}
        last = 0.0
        for case in RETRIEVAL_CASES:
            if not scopes[case.case_id]:
                hits[case.case_id] = []  # unchanged by filtering: the composite reuses the stored run
                continue
            wait = args.cohere_interval - (time.monotonic() - last)
            if wait > 0:
                time.sleep(wait)
            last = time.monotonic()
            hits[case.case_id] = strategy_hits("split · plain", case, queries[case.case_id])
        settings.rerank_enabled = False
        fallbacks = sum(1 for step in ev._rerank_steps if step.get("degraded"))
        scoped_cohere = score("split · plain + Cohere on filtered questions", {**hits})
        # Unnamed questions are unchanged by filtering, so reuse the stored open Cohere run for them.
        if cohere_open:
            results.append(
                composite(
                    "split · plain + Cohere on every question",
                    scoped_cohere,
                    cohere_open,
                    scopes,
                )
            )
        notes.append(f"Cohere on filtered questions: {fallbacks} calls fell back to the heuristic.")

    if args.decompose:
        CACHE.mkdir(parents=True, exist_ok=True)
        cache_file = CACHE / "decompose.json"
        cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
        seconds: list[float] = []
        plans: dict[str, list[Step]] = {}
        for case in RETRIEVAL_CASES:
            if scopes[case.case_id]:
                continue  # a named project needs no chain: it is filtered directly
            steps, took = make_plan(queries[case.case_id], cache)
            plans[case.case_id] = steps
            if took is not None:
                seconds.append(took)
        cache_file.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        sources = sorted({entry["source"] for entry in cache.values() if entry.get("source")})
        if sources:
            notes.append(
                "**Plans were not produced by an LLM in this run**: they were loaded from the cache, source "
                + "; ".join(sources)
                + ". The scores are therefore an upper bound for a decomposer that splits exactly these "
                "questions, and say nothing about LLM latency or about wrongly split questions."
            )
        for mode in ("parallel", "hops"):
            hits = {}
            for case in RETRIEVAL_CASES:
                plan = plans.get(case.case_id)
                if plan is None:
                    hits[case.case_id] = strategy_hits("split · plain", case, queries[case.case_id])
                else:
                    hits[case.case_id] = decomposed_hits(case, queries[case.case_id], plan, mode)
            label = (
                "parallel sub-queries" if mode == "parallel" else "dependent hops (hop 2 filtered to hop 1's project)"
            )
            results.append(score(f"split · plain + decomposition, {label}", hits))
        split_counts: dict[str, list[int]] = {}
        for case_id, steps in plans.items():
            kind = next(c.kind for c in RETRIEVAL_CASES if c.case_id == case_id)
            split_counts.setdefault(kind, []).append(len(steps))
        summary = "; ".join(
            f"{kind}: {sum(1 for n in counts if n > 1)}/{len(counts)} split"
            for kind, counts in sorted(split_counts.items())
        )
        notes.append(
            f"Decomposition ran on the {len(plans)} questions that name no project. Split per kind: {summary}."
        )
        if seconds:
            ordered = sorted(seconds)
            notes.append(
                f"LLM planning time per question: p50 {statistics.median(seconds):.2f}s, "
                f"p95 {ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]:.2f}s "
                f"({settings.gemini_model_fast}, {len(seconds)} calls)."
            )
        notes.append(
            "Plans: "
            + " | ".join(
                f"{case_id} -> "
                + " ; ".join(step.query + (" [dep]" if step.depends_on_previous else "") for step in steps)
                for case_id, steps in plans.items()
                if len(steps) > 1
            )
        )

    meta = {
        "when": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "cases": len(RETRIEVAL_CASES),
        "answerable": answerable,
        "named": named,
        "unnamed": answerable - named,
        "notes": notes,
    }
    markdown = render(results, meta)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "retrieval_routing.md").write_text(markdown, encoding="utf-8")
    (args.out / "retrieval_routing.json").write_text(
        json.dumps({"meta": meta, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
