# Retrieval eval - dense vs hybrid vs hybrid + rerank

Run: 2026-12-09 15:54 UTC | 82 questions (7 unanswerable) | 136 chunks from 34 seed documents | embedding `local:BAAI/bge-m3` | top_k=5 | title header on every chunk: **on**

## Results

| Config | recall@5 | complete@5 | MRR | p50 (s) | p95 (s) | Calls | Fell back |
| --- | --- | --- | --- | --- | --- | --- | --- |
| dense only | 0.907 | 0.893 | 0.755 | 0.081 | 0.118 | 246 | - |
| hybrid (dense + BM25, RRF) | 0.947 | 0.893 | 0.821 | 0.080 | 0.111 | 246 | - |
| hybrid + Cohere rerank | 0.880 | 0.827 | 0.768 | 0.694 | 2.786 | 82 | 0 |
| hybrid + local bge-reranker-v2-m3 | n/a | n/a | n/a | n/a | n/a | - | not measured: no reranker server at http://localhost:8082 |

## Verdict on rerank

- **hybrid + Cohere rerank**: DROP - the MRR gain is below the +0.05 bar for a clear improvement (MRR -0.053, recall@5 -0.067, p95 2.79s).

Rule: keep a reranker only if MRR rises by at least 0.05 over hybrid, no call falls back to the heuristic, and p95 retrieval time is at most 50% of `chat_latency_budget_seconds` (5.0s), leaving the rest for the LLM and verifier.

## By question kind (recall@k / complete@k / MRR)

`complete` needs every passage the answer depends on (both sides of a comparison, both steps of a chain; one row for a price range). For single-passage kinds it equals recall.

| Config | compare (n=8) | followup (n=8) | no_project (n=8) | overview (n=10) | paraphrase (n=6) | policy (n=10) | price (n=5) | price_range (n=7) | two_step (n=6) | typo (n=7) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| dense only | 1.00 / 1.00 / 0.94 | 1.00 / 1.00 / 0.88 | 0.62 / 0.62 / 0.46 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 0.83 | 1.00 / 1.00 / 0.90 | 1.00 / 1.00 / 0.90 | 1.00 / 1.00 / 0.73 | 0.67 / 0.50 / 0.34 | 0.71 / 0.71 / 0.41 |
| hybrid (dense + BM25, RRF) | 1.00 / 0.88 / 0.94 | 1.00 / 1.00 / 0.92 | 0.88 / 0.88 / 0.65 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 0.78 | 1.00 / 1.00 / 0.95 | 1.00 / 1.00 / 0.90 | 1.00 / 1.00 / 0.66 | 0.67 / 0.17 / 0.58 | 0.86 / 0.86 / 0.69 |
| hybrid + Cohere rerank | 1.00 / 0.88 / 0.73 | 0.75 / 0.75 / 0.65 | 0.88 / 0.88 / 0.88 | 1.00 / 1.00 / 0.93 | 0.67 / 0.67 / 0.44 | 0.90 / 0.90 / 0.69 | 1.00 / 1.00 / 0.84 | 1.00 / 1.00 / 0.93 | 1.00 / 0.50 / 1.00 | 0.57 / 0.57 / 0.57 |

## Unanswerable questions: can the score tell?

Mean score of the top hit for questions that have an answer vs. ones that have none, and the chance that an answerable question's top score beats an unanswerable one's (AUC; 0.5 = no signal, 1.0 = a threshold separates them). The score is the reranker's when rerank is on, otherwise the fused retrieval score, so only rows with the same scale are comparable.

| Config | answerable top-1 | unanswerable top-1 | AUC |
| --- | --- | --- | --- |
| dense only | 0.814 | 0.801 | 0.610 |
| hybrid (dense + BM25, RRF) | 0.776 | 0.676 | 0.677 |
| hybrid + Cohere rerank | 0.651 | 0.442 | 0.779 |

## Rank of the first relevant chunk, per question

`-` means no relevant chunk in the top 5. Rank 1 is best. A trailing `*` marks a case whose evidence is incomplete (a comparison missing one side, a chain missing one step). Unanswerable questions show the top hit's score instead of a rank.

| Question | Kind | dense only | hybrid (dense + BM25, RRF) | hybrid + Cohere rerank |
| --- | --- | --- | --- | --- |
| palma-2pn-price | price | 1 | 1 | 1 |
| palma-3pn-lift-area | price | 1 | 1 | 1 |
| palma-amenity-floor | overview | 1 | 1 | 3 |
| palma-handover | overview | 1 | 1 | 1 |
| palma-developer | overview | 1 | 1 | 1 |
| hai-au-early-payment | policy | 1 | 1 | 3 |
| hai-au-loan-term | policy | 1 | 1 | 1 |
| hai-au-deposit | policy | 2 | 1 | 3 |
| hai-au-shape | overview | 1 | 1 | 1 |
| hai-au-street | overview | 1 | 1 | 1 |
| ha08-vinmec | policy | 2 | 1 | 1 |
| ha08-finishing-package | policy | 1 | 1 | 1 |
| ha08-interest-after-grace | policy | 1 | 1 | 1 |
| beverly-early-bird | policy | 1 | 1 | 1 |
| beverly-installments | policy | 1 | 1 | 5 |
| beverly-loan | policy | 1 | 1 | -* |
| beverly-studio-price | price | 1 | 1 | 1 |
| beverly-3br-area | price | 2 | 2 | 5 |
| zurich-zr2-gift | policy | 1 | 2 | 1 |
| zurich-developer | overview | 1 | 1 | 1 |
| zurich-handover | overview | 1 | 1 | 1 |
| zurich-2br-price | price | 1 | 1 | 1 |
| pavilion-p4-floors | overview | 1 | 1 | 1 |
| pavilion-frontage | overview | 1 | 1 | 1 |
| pavilion-handover | overview | 1 | 1 | 1 |
| cmp-beverly-london-2br | compare | 1 | 1 | 2 |
| cmp-paris-zenpark-1br | compare | 2 | 1 | 2 |
| cmp-beverly-zurich-loan | compare | 1 | 2* | 2* |
| cmp-palma-pavilion-developer | compare | 1 | 1 | 1 |
| cmp-haiau-saobien-prepay | compare | 1 | 1 | 3 |
| cmp-london-paris-handover | compare | 1 | 1 | 1 |
| cmp-pavilion-zurich-3br | compare | 1 | 1 | 1 |
| cmp-ngoctrai-saobien-zero-rate | compare | 1 | 1 | 1 |
| fu-beverly-3br | followup | 1 | 1 | 1 |
| fu-palma-developer | followup | 2 | 1 | -* |
| fu-haiau-deposit | followup | 1 | 1 | 1 |
| fu-zurich-3br | followup | 1 | 1 | 1 |
| fu-paris-4br | followup | 2 | 3 | 1 |
| fu-beverly-discount | followup | 1 | 1 | -* |
| fu-senique-units | followup | 1 | 1 | 1 |
| fu-zenpark-prepay | followup | 1 | 1 | 5 |
| np-clock-tower | no_project | -* | 2 | 1 |
| np-pool-50m | no_project | -* | -* | -* |
| np-golf-3d | no_project | 1 | 1 | 1 |
| np-long-beach | no_project | 1 | 1 | 1 |
| np-capitaland | no_project | -* | 3 | 1 |
| np-68m-per-sqm | no_project | 1 | 1 | 1 |
| np-parking-gift | no_project | 3 | 3 | 1 |
| np-smart-home | no_project | 3 | 1 | 1 |
| pp-ngoctrai-holding-fee | paraphrase | 2 | 3 | -* |
| pp-palma-move-in | paraphrase | 1 | 1 | 1 |
| pp-zurich-builder | paraphrase | 1 | 1 | 1 |
| pp-saobien-lump-sum | paraphrase | 2 | 3 | -* |
| pp-london-early-buyer | paraphrase | 1 | 1 | 3 |
| pp-paris-no-guarantee | paraphrase | 1 | 1 | 3 |
| ty-beverly-2br | typo | 3 | 2 | 1 |
| ty-palma-handover | typo | 1 | 1 | 1 |
| ty-zurich-developer | typo | 1 | 1 | 1 |
| ty-haiau-deposit | typo | 5 | 1 | -* |
| ty-pavilion-studio | typo | 3 | 3 | 1 |
| ty-beverly-loan | typo | -* | -* | -* |
| ty-zenpark-prepay | typo | -* | 1 | -* |
| pr-under-2b | price_range | 4 | 3 | 1 |
| pr-2br-under-4b | price_range | 1 | 1 | 1 |
| pr-3br-for-3b | price_range | 1 | 2 | 1 |
| pr-3br-around-5b | price_range | 2 | 1 | 1 |
| pr-over-10b | price_range | 1 | 1 | 1 |
| pr-studio-1-5b | price_range | 1 | 2 | 1 |
| pr-1br-2-5-to-3b | price_range | 3 | 4 | 2 |
| un-beverly-management-fee | unanswerable | score 0.830 | score 0.500 | score 0.404 |
| un-palma-infinity-pool | unanswerable | score 0.791 | score 0.600 | score 0.485 |
| un-zurich-rental-price | unanswerable | score 0.852 | score 0.750 | score 0.497 |
| un-london-floating-rate | unanswerable | score 0.807 | score 0.550 | score 0.395 |
| un-other-project | unanswerable | score 0.791 | score 0.833 | score 0.622 |
| un-senique-warranty | unanswerable | score 0.823 | score 1.000 | score 0.571 |
| un-off-topic | unanswerable | score 0.714 | score 0.500 | score 0.122 |
| ts-clock-tower-loan | two_step | 5* | 2* | 1* |
| ts-pool-50m-discount | two_step | -* | -* | 1* |
| ts-long-beach-deposit | two_step | 3 | 1* | 1* |
| ts-masterise-2br-price | two_step | 2 | 1* | 1 |
| ts-capitaland-handover | two_step | -* | -* | 1 |
| ts-parking-gift-2br | two_step | 1 | 1 | 1 |

## Method and caveats

- Corpus: every `.docx` in `seed-data/documents/internal` and `public` (the conflict demo is left out), parsed and chunked with the production chunker, indexed into a throw-away Qdrant collection with both dense and BM25 vectors, embedded through the production `texts_for_embedding` (so the title header is on or off exactly as in the header flag above). Questions are never scoped to a project, which is the worst case: production scopes a question that names exactly one project, so these numbers understate it for single-project questions and match it for comparisons, no-name questions and price ranges. Follow-ups are retrieved with the chat history folded in by `agent_pipeline._retrieval_query`.
- A returned chunk is relevant when its document title contains an evidence pair's document and its text contains the pair's phrase (`eval/golden_dataset.py::RETRIEVAL_CASES`). Rank counts the first relevant chunk among the chunks `retrieve` returns; unanswerable questions are left out of recall and MRR.
- Latency is one `retrieve` call: query embedding, Qdrant and rerank, without the LLM. The chat budget is 5.0s end to end. Query-embedding cache is cleared before each call. p95 over few samples is close to the maximum.
- A call that fell back to the heuristic (provider timeout, rate limit, server down) is counted in `Fell back`; any non-zero count makes that row's scores unreliable.
- Small sample (82 questions, 136 chunks): differences of one or two questions are within noise; treat the table as a regression check, not a benchmark.

Reproduce: see `scripts/eval_retrieval.py` (needs Qdrant, the embeddings service, and for the rerank rows `COHERE_API_KEY` and/or `docker compose --profile reranker up -d reranker`).
