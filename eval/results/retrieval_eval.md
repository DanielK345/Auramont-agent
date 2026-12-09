# Retrieval eval - dense vs hybrid vs hybrid + rerank

Run: 2026-12-09 14:12 UTC | 25 questions | 136 chunks from 34 seed documents | embedding `local:BAAI/bge-m3` | top_k=5

## Results

| Config | recall@5 | MRR | p50 (s) | p95 (s) | Calls | Fell back |
| --- | --- | --- | --- | --- | --- | --- |
| dense only | 0.880 | 0.753 | 0.096 | 0.189 | 75 | - |
| hybrid (dense + BM25, RRF) | 0.920 | 0.840 | 0.085 | 0.113 | 75 | - |
| hybrid + Cohere rerank | 1.000 | 0.824 | 0.745 | 1.286 | 25 | 0 |
| hybrid + local bge-reranker-v2-m3 | 0.960 | 0.893 | 42.328 | 53.576 | 25 | 0 |

## Verdict on rerank

- **hybrid + Cohere rerank**: DROP - the MRR gain is below the +0.05 bar for a clear improvement (MRR -0.016, recall@5 +0.080, p95 1.29s).
- **hybrid + local bge-reranker-v2-m3**: TOO SLOW - clear gain, but p95 53.58s exceeds 2.5s, the 50% of the 5.0s chat budget that retrieval may use (MRR +0.053, recall@5 +0.040, p95 53.58s).

Rule: keep a reranker only if MRR rises by at least 0.05 over hybrid, no call falls back to the heuristic, and p95 retrieval time is at most 50% of `chat_latency_budget_seconds` (5.0s), leaving the rest for the LLM and verifier.

## MRR by question kind

| Config | overview | policy | price |
| --- | --- | --- | --- |
| dense only | 0.900 | 0.483 | 1.000 |
| hybrid (dense + BM25, RRF) | 0.950 | 0.700 | 0.900 |
| hybrid + Cohere rerank | 0.933 | 0.707 | 0.840 |
| hybrid + local bge-reranker-v2-m3 | 0.950 | 0.883 | 0.800 |

## Rank of the first relevant chunk, per question

`-` means no relevant chunk in the top 5. Rank 1 is best.

| Question | Kind | dense only | hybrid (dense + BM25, RRF) | hybrid + Cohere rerank | hybrid + local bge-reranker-v2-m3 |
| --- | --- | --- | --- | --- | --- |
| palma-2pn-price | price | 1 | 1 | 1 | 1 |
| palma-3pn-lift-area | price | 1 | 1 | 1 | 1 |
| palma-amenity-floor | overview | - | 2 | 3 | 2 |
| palma-handover | overview | 1 | 1 | 1 | 1 |
| palma-developer | overview | 1 | 1 | 1 | 1 |
| hai-au-early-payment | policy | 2 | 2 | 3 | 1 |
| hai-au-loan-term | policy | 3 | 1 | 1 | 2 |
| hai-au-deposit | policy | 3 | 1 | 3 | 3 |
| hai-au-shape | overview | 1 | 1 | 1 | 1 |
| hai-au-street | overview | 1 | 1 | 1 | 1 |
| ha08-vinmec | policy | 1 | 1 | 1 | 1 |
| ha08-finishing-package | policy | 3 | 1 | 1 | 1 |
| ha08-interest-after-grace | policy | 1 | 1 | 1 | 1 |
| beverly-early-bird | policy | 3 | 1 | 1 | 1 |
| beverly-installments | policy | - | - | 5 | 1 |
| beverly-loan | policy | - | - | 5 | 1 |
| beverly-studio-price | price | 1 | 1 | 1 | 1 |
| beverly-3br-area | price | 1 | 2 | 5 | - |
| zurich-zr2-gift | policy | 1 | 2 | 1 | 1 |
| zurich-developer | overview | 1 | 1 | 1 | 1 |
| zurich-handover | overview | 1 | 1 | 1 | 1 |
| zurich-2br-price | price | 1 | 1 | 1 | 1 |
| pavilion-p4-floors | overview | 1 | 1 | 1 | 1 |
| pavilion-frontage | overview | 1 | 1 | 1 | 1 |
| pavilion-handover | overview | 1 | 1 | 1 | 1 |

## Method and caveats

- Corpus: every `.docx` in `seed-data/documents/internal` and `public` (the conflict demo is left out), parsed and chunked with the production chunker, indexed into a throw-away Qdrant collection with both dense and BM25 vectors. Questions are not scoped to a project, so near-identical templates of 17 projects compete with each other.
- A returned chunk is relevant when its document title contains the case's `relevant_doc` and its text contains `relevant_text` (`eval/golden_dataset.py::RETRIEVAL_CASES`). Rank counts the first relevant chunk among the chunks `retrieve` returns.
- Latency is one `retrieve` call: query embedding, Qdrant and rerank, without the LLM. The chat budget is 5.0s end to end. Query-embedding cache is cleared before each call. p95 over few samples is close to the maximum.
- The local reranker was measured in a second phase with the embeddings server stopped: its retrieval used query vectors stored in phase 1, and each latency includes that question's stored embedding time, so it is comparable with the other rows.
- A call that fell back to the heuristic (provider timeout, rate limit, server down) is counted in `Fell back`; any non-zero count makes that row's scores unreliable.
- Small sample (25 questions, 136 chunks): differences of one or two questions are within noise; treat the table as a regression check, not a benchmark.

Reproduce: see `scripts/eval_retrieval.py` (needs Qdrant, the embeddings service, and for the rerank rows `COHERE_API_KEY` and/or `docker compose --profile reranker up -d reranker`).
