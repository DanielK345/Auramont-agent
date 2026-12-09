# Retrieval routing eval - header vs project filter vs Cohere vs decomposition

Run: 2026-12-09 17:22 UTC | 82 questions (75 answerable) | hybrid, top_k=5 | 52 questions name a project, 23 do not

## Strategies

| Strategy | recall@5 | complete@5 | MRR |
| --- | --- | --- | --- |
| open · plain | 0.827 | 0.773 | 0.711 |
| open · header | 0.947 | 0.893 | 0.814 |
| scoped · plain | 0.933 | 0.880 | 0.749 |
| scoped · header | 0.947 | 0.893 | 0.828 |
| scoped+multi · plain | 0.933 | 0.907 | 0.785 |
| scoped+multi · header | 0.947 | 0.893 | 0.823 |
| split · plain | 0.933 | 0.907 | 0.769 |
| split · header | 0.947 | 0.893 | 0.826 |
| split · plain, Cohere only when no project is named | 0.960 | 0.920 | 0.847 |

## MRR / complete@k by question kind

| Strategy | compare | followup | no_project | overview | paraphrase | policy | price | price_range | two_step | typo |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| open · plain | 0.79 / 0.62 | 0.75 / 0.75 | 0.88 / 1.00 | 0.95 / 1.00 | 0.33 / 0.33 | 0.70 / 0.80 | 0.90 / 1.00 | 0.52 / 1.00 | 0.58 / 0.33 | 0.55 / 0.71 |
| open · header | 0.94 / 0.88 | 0.92 / 1.00 | 0.65 / 0.88 | 1.00 / 1.00 | 0.69 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.69 / 0.86 |
| scoped · plain | 0.73 / 0.62 | 0.79 / 1.00 | 0.88 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.80 / 1.00 | 0.55 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| scoped · header | 0.94 / 0.88 | 0.92 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| scoped+multi · plain | 0.88 / 0.88 | 0.85 / 1.00 | 0.94 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.90 / 1.00 | 0.55 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| scoped+multi · header | 0.88 / 0.88 | 0.94 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| split · plain | 0.81 / 0.88 | 0.79 / 1.00 | 0.94 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.90 / 1.00 | 0.52 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| split · header | 0.94 / 0.88 | 0.92 / 1.00 | 0.65 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| split · plain, Cohere only when no project is named | 0.81 / 0.88 | 0.79 / 1.00 | 1.00 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.90 / 1.00 | 0.93 / 1.00 | 1.00 / 0.50 | 0.62 / 0.86 |

n per kind: compare 8, followup 8, no_project 8, overview 10, paraphrase 6, policy 10, price 5, price_range 7, two_step 6, typo 7

**Retrieval-stage latency of the two-step questions, Cohere on (production timeout 1.5s), 6 questions x 2 runs:**

| Path | p50 (s) | p95 (s) | mean LLM plan (s) | split | complete@5 | MRR | Cohere fell back |
| --- | --- | --- | --- | --- | --- | --- | --- |
| no decomposition (one search, Cohere) | 0.66 | 0.88 | 0.00 | 0/12 | 3/6 | 1.00 | 0 |
| decomposition, Cohere on every step | 2.73 | 3.18 | 1.42 | 10/12 | 6/6 | 1.00 | 0 |
| decomposition, first step not reranked | 1.94 | 2.62 | 1.25 | 10/12 | 6/6 | 0.89 | 0 |
