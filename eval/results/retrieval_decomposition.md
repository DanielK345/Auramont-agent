# Retrieval routing eval - header vs project filter vs Cohere vs decomposition

Run: 2026-12-09 17:04 UTC | 82 questions (75 answerable) | hybrid, top_k=5 | 52 questions name a project, 23 do not

## Strategies

| Strategy | recall@5 | complete@5 | MRR |
| --- | --- | --- | --- |
| open · plain | 0.827 | 0.773 | 0.722 |
| open · header | 0.947 | 0.893 | 0.817 |
| scoped · plain | 0.933 | 0.880 | 0.760 |
| scoped · header | 0.947 | 0.893 | 0.821 |
| scoped+multi · plain | 0.933 | 0.907 | 0.765 |
| scoped+multi · header | 0.947 | 0.893 | 0.823 |
| split · plain | 0.933 | 0.907 | 0.763 |
| split · header | 0.947 | 0.893 | 0.828 |
| split · plain, Cohere only when no project is named | 0.960 | 0.920 | 0.840 |
| split · plain + decomposition, parallel sub-queries | 0.960 | 0.920 | 0.798 |
| split · plain + decomposition, dependent hops, LLM plans every unnamed question | 0.960 | 0.960 | 0.789 |
| split · plain + decomposition, dependent hops, production gate (`needs_planning`) | 0.960 | 0.960 | 0.774 |

## MRR / complete@k by question kind

| Strategy | compare | followup | no_project | overview | paraphrase | policy | price | price_range | two_step | typo |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| open · plain | 0.79 / 0.62 | 0.75 / 0.75 | 0.92 / 1.00 | 0.95 / 1.00 | 0.33 / 0.33 | 0.75 / 0.80 | 0.90 / 1.00 | 0.52 / 1.00 | 0.58 / 0.33 | 0.55 / 0.71 |
| open · header | 0.94 / 0.88 | 0.92 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.69 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.69 / 0.86 |
| scoped · plain | 0.73 / 0.62 | 0.85 / 1.00 | 0.88 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.90 / 1.00 | 0.52 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| scoped · header | 0.94 / 0.88 | 0.94 / 1.00 | 0.65 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.90 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| scoped+multi · plain | 0.88 / 0.88 | 0.85 / 1.00 | 0.88 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.70 / 1.00 | 0.55 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| scoped+multi · header | 0.88 / 0.88 | 0.94 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| split · plain | 0.81 / 0.88 | 0.79 / 1.00 | 0.94 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.80 / 1.00 | 0.52 / 1.00 | 0.58 / 0.33 | 0.62 / 0.86 |
| split · header | 0.92 / 0.88 | 0.94 / 1.00 | 0.67 / 0.88 | 1.00 / 1.00 | 0.92 / 1.00 | 0.95 / 1.00 | 0.90 / 1.00 | 0.66 / 1.00 | 0.58 / 0.17 | 0.62 / 0.86 |
| split · plain, Cohere only when no project is named | 0.81 / 0.88 | 0.79 / 1.00 | 1.00 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.80 / 1.00 | 0.93 / 1.00 | 1.00 / 0.50 | 0.62 / 0.86 |
| split · plain + decomposition, parallel sub-queries | 0.81 / 0.88 | 0.85 / 1.00 | 0.92 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.90 / 1.00 | 0.52 / 1.00 | 0.89 / 0.50 | 0.62 / 0.86 |
| split · plain + decomposition, dependent hops, LLM plans every unnamed question | 0.81 / 0.88 | 0.79 / 1.00 | 0.94 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.80 / 1.00 | 0.55 / 1.00 | 0.89 / 1.00 | 0.62 / 0.86 |
| split · plain + decomposition, dependent hops, production gate (`needs_planning`) | 0.81 / 0.88 | 0.79 / 1.00 | 0.85 / 1.00 | 0.95 / 1.00 | 0.59 / 0.83 | 0.83 / 1.00 | 0.70 / 1.00 | 0.55 / 1.00 | 0.89 / 1.00 | 0.62 / 0.86 |

n per kind: compare 8, followup 8, no_project 8, overview 10, paraphrase 6, policy 10, price 5, price_range 7, two_step 6, typo 7

LLM plans (gate bypassed), questions split into 2+ steps per kind: compare 8/8; followup 6/8; no_project 0/8; overview 1/10; paraphrase 0/6; policy 1/10; price 0/5; price_range 0/7; two_step 6/6; typo 0/7; unanswerable 0/7.

Production gate `needs_planning` lets through: compare 7/8; followup 3/8; no_project 0/8; overview 2/10; paraphrase 2/6; policy 3/10; price 0/5; price_range 2/7; two_step 5/6; typo 0/7; unanswerable 2/7.

LLM planning time per question: p50 1.16s, p95 1.90s (82 calls).

Plans that split: beverly-early-bird -> Early Bird của The Beverly chiết khấu bao nhiêu ; Cho bao nhiêu căn đầu tiên [dep] | pavilion-frontage -> The Pavilion nằm mặt đường nào? ; Rộng bao nhiêu? [dep] | cmp-beverly-london-2br -> Giá căn 2 phòng ngủ The Beverly ; Giá căn 2 phòng ngủ The London [dep] | cmp-paris-zenpark-1br -> Căn 1 phòng ngủ ở The Paris giá bao nhiêu? ; Căn 1 phòng ngủ ở The Zenpark giá bao nhiêu? [dep] | cmp-beverly-zurich-loan -> Chính sách vay của The Beverly ; Chính sách vay của The Zurich [dep] | cmp-palma-pavilion-developer -> Chủ đầu tư của The Palma là ai? ; Chủ đầu tư của The Pavilion là ai? [dep] | cmp-haiau-saobien-prepay -> Hải Âu chiết khấu khi thanh toán sớm 100% là bao nhiêu ; Sao Biển chiết khấu khi thanh toán sớm 100% là bao nhiêu [dep] | cmp-london-paris-handover -> Bàn giao The London khi nào? ; Bàn giao The Paris khi nào? [dep] | cmp-pavilion-zurich-3br -> Căn 3 ngủ The Pavilion giá bao nhiêu? ; Căn 3 ngủ The Zurich giá bao nhiêu? [dep] | cmp-ngoctrai-saobien-zero-rate -> Lãi suất 0% hỗ trợ vay ở Ngọc Trai kéo dài đến khi nào? ; Lãi suất 0% hỗ trợ vay ở Sao Biển kéo dài đến khi nào? [dep] | fu-beverly-3br -> Căn 2 ngủ The Beverly giá bao nhiêu? ; Căn 3 ngủ giá bao nhiêu [dep] | fu-haiau-deposit -> Hải Âu vay mua biệt thự được tối đa mấy năm? ; Đặt cọc bao nhiêu? [dep] | fu-zurich-3br -> Giá căn studio The Zurich ; Giá căn 3 ngủ The Zurich [dep] | fu-beverly-discount -> The Beverly có hỗ trợ vay không? ; Chiết khấu của The Beverly là bao nhiêu? [dep] | fu-senique-units -> The Senique Hanoi bàn giao khi nào? ; Tổng số căn của dự án này là bao nhiêu? [dep] | fu-zenpark-prepay -> The Zenpark có quà tặng gì không? ; Thế thanh toán sớm? [dep] | ts-clock-tower-loan -> Dự án có tháp đồng hồ biểu tượng ; Vay 70% được ân hạn nợ gốc đến khi nào [dep] | ts-pool-50m-discount -> Dự án có bể bơi 50m ; Thanh toán nhanh được chiết khấu bao nhiêu [dep] | ts-long-beach-deposit -> Khu có phố thương mại ven biển như Long Beach ; Đặt cọc biệt thự bao nhiêu [dep] | ts-masterise-2br-price -> Dự án của Masterise Homes ; Căn 2PN giá bao nhiêu [dep] | ts-capitaland-handover -> Dự án của CapitaLand bàn giao khi nào ; Có những loại căn nào [dep] | ts-parking-gift-2br -> Dự án nào tặng 2 năm phí gửi ô tô ; Căn 2 phòng ngủ giá bao nhiêu [dep]
