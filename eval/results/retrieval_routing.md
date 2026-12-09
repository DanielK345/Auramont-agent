# Retrieval routing eval - header vs project filter vs Cohere vs decomposition

Run: 2026-12-09 16:38 UTC | 82 questions (75 answerable) | hybrid, top_k=5 | 52 questions name a project, 23 do not

## Strategies

| Strategy | recall@5 | complete@5 | MRR |
| --- | --- | --- | --- |
| open · plain | 0.827 | 0.773 | 0.718 |
| open · header | 0.947 | 0.893 | 0.812 |
| scoped · plain | 0.933 | 0.880 | 0.763 |
| scoped · header | 0.947 | 0.893 | 0.830 |
| scoped+multi · plain | 0.933 | 0.907 | 0.763 |
| scoped+multi · header | 0.947 | 0.893 | 0.821 |
| split · plain | 0.933 | 0.907 | 0.776 |
| split · header | 0.947 | 0.893 | 0.821 |
| split · plain, Cohere only when no project is named | 0.960 | 0.920 | 0.854 |
| split · plain + Cohere on every question | 0.987 | 0.933 | 0.880 |
| split · plain + decomposition, parallel sub-queries | 0.960 | 0.920 | 0.818 |
| split · plain + decomposition, dependent hops (hop 2 filtered to hop 1's project) | 0.960 | 0.960 | 0.789 |

## MRR / complete@k by question kind

| Strategy | compare | followup | no_project | overview | paraphrase | policy | price | price_range | two_step | typo |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| open · plain | 0.79 / 0.62 | 0.75 / 0.75 | 0.92 / 1.00 | 0.95 / 1.00 | 0.33 / 0.33 | 0.70 / 0.80 | 0.90 / 1.00 | 0.55 / 1.00 | 0.58 / 0.33 | 0.55 / 0.71 |
| open · header | 0.94 / 0.88 | 0.92 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.64 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.69 / 0.86 |
| scoped · plain | 0.73 / 0.62 | 0.85 / 1.00 | 0.94 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.80 / 1.00 | 0.55 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| scoped · header | 0.94 / 0.88 | 0.94 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| scoped+multi · plain | 0.88 / 0.88 | 0.79 / 1.00 | 0.88 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.80 / 1.00 | 0.52 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| scoped+multi · header | 0.88 / 0.88 | 0.92 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| split · plain | 0.81 / 0.88 | 0.85 / 1.00 | 0.94 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.90 / 1.00 | 0.52 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| split · header | 0.94 / 0.88 | 0.92 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.90 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| split · plain, Cohere only when no project is named | 0.81 / 0.88 | 0.85 / 1.00 | 1.00 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.90 / 1.00 | 0.93 / 1.00 | 1.00 / 0.50 | 0.62 / 0.86 |
| split · plain + Cohere on every question | 0.84 / 0.88 | 0.91 / 1.00 | 1.00 / 1.00 | 0.93 / 1.00 | 0.65 / 1.00 | 0.95 / 1.00 | 0.87 / 1.00 | 0.93 / 1.00 | 1.00 / 0.50 | 0.64 / 0.86 |
| split · plain + decomposition, parallel sub-queries | 0.81 / 0.88 | 0.85 / 1.00 | 0.94 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 1.00 / 1.00 | 0.55 / 1.00 | 1.00 / 0.50 | 0.62 / 0.86 |
| split · plain + decomposition, dependent hops (hop 2 filtered to hop 1's project) | 0.81 / 0.88 | 0.79 / 1.00 | 0.94 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.70 / 1.00 | 0.52 / 1.00 | 1.00 / 1.00 | 0.62 / 0.86 |

n per kind: compare 8, followup 8, no_project 8, overview 10, paraphrase 6, policy 10, price 5, price_range 7, two_step 6, typo 7

Cohere on filtered questions: 0 calls fell back to the heuristic.

**Plans were not produced by an LLM in this run**: they were loaded from the cache, source assistant-written stand-in (Gemini key invalid). The scores are therefore an upper bound for a decomposer that splits exactly these questions, and say nothing about LLM latency or about wrongly split questions.

Decomposition ran on the 25 questions that name no project. Split per kind: no_project: 0/8 split; price_range: 0/7 split; two_step: 6/6 split; typo: 0/2 split; unanswerable: 0/2 split.

Plans: ts-clock-tower-loan -> Dự án nào có tháp đồng hồ biểu tượng ; Hỗ trợ vay 70% được ân hạn nợ gốc đến khi nào [dep] | ts-pool-50m-discount -> Dự án nào có bể bơi 50m ; Thanh toán nhanh được chiết khấu bao nhiêu [dep] | ts-long-beach-deposit -> Khu nào có phố thương mại ven biển như Long Beach ; Đặt cọc biệt thự bao nhiêu [dep] | ts-masterise-2br-price -> Dự án nào của Masterise Homes ; Căn 2PN giá bao nhiêu [dep] | ts-capitaland-handover -> Dự án nào của CapitaLand ; Bàn giao khi nào và có những loại căn nào [dep] | ts-parking-gift-2br -> Dự án nào tặng 2 năm phí gửi ô tô ; Căn 2 ngủ giá bao nhiêu [dep]
