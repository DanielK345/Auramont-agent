# Retrieval eval — dense vs hybrid vs hybrid + rerank

Run: 2026-12-09 13:03 UTC · 25 questions · 136 chunks from 34 seed documents · embedding `local:BAAI/bge-m3` · top_k=5

| Config | recall@5 | MRR | p50 (s) | p95 (s) | Missed |
| --- | --- | --- | --- | --- | --- |
| dense only | 0.880 | 0.753 | 0.112 | 0.211 | palma-amenity-floor, beverly-installments, beverly-loan |
| hybrid (dense + BM25, RRF) | 0.920 | 0.840 | 0.118 | 0.212 | beverly-installments, beverly-loan |
| hybrid + rerank | n/a | n/a | n/a | n/a | not measured: COHERE_API_KEY is empty |

MRR by question kind:

| Config | overview | policy | price |
| --- | --- | --- | --- |
| dense only | 0.900 | 0.483 | 1.000 |
| hybrid (dense + BM25, RRF) | 0.950 | 0.700 | 0.900 |

Latency is one `retrieve` call (query embedding + Qdrant + rerank), without the LLM; the chat budget is 5.0s end to end.
