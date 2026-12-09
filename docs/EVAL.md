# Đánh giá chất lượng retrieval

Tài liệu này mô tả cách đo chất lượng tìm kiếm tài liệu (retrieval) của hệ thống: bộ câu hỏi nằm ở đâu, golden dataset ghi gì, đo chỉ số nào và tính ra sao, chạy lệnh nào, và kết quả hiện tại. Bảng số liệu gốc, tự sinh sau mỗi lần chạy, nằm ở [eval/results/retrieval_eval.md](../eval/results/retrieval_eval.md).

## Các lớp đánh giá trong repo

Retrieval chỉ là một lớp. Cả bốn lớp bổ sung cho nhau, vì mỗi lớp trả lời một câu hỏi khác.

| Lớp | Trả lời câu hỏi | Chạy thế nào |
| --- | --- | --- |
| **Retrieval eval** (tài liệu này) | Retriever có tìm đúng đoạn tài liệu không? | `scripts/eval_retrieval.py` |
| Golden regression | Định tuyến và ghép câu trả lời có còn đúng khi sửa code? LLM được thay bằng bản giả, nên không cần API key | `tests/test_services/test_golden_regression.py` |
| DeepEval | Chất lượng câu trả lời khi có LLM thật | `eval/deepeval_suite.py` |
| Graders trên trace | Các lượt chạy thật đã ghi lại có vi phạm quy tắc nào (không bám nguồn, bỏ qua tool, quá độ trễ)? | `scripts/run_eval.py` |

## Bộ câu hỏi

**82 câu hỏi retrieval** trong [eval/golden_dataset.py](../eval/golden_dataset.py) dưới tên `RETRIEVAL_CASES` (kiểu `RetrievalCase`): 25 câu gốc (đơn giản, nêu tên dự án, diễn đạt gần với tài liệu) và 57 câu khó thêm sau khi lần đo đầu cho thấy bộ gốc quá dễ.

| Loại | Số câu | Ý nghĩa |
| --- | --- | --- |
| `price` | 5 | Giá và diện tích theo loại căn |
| `policy` | 10 | Chính sách bán hàng: chiết khấu, vay, đợt thanh toán, quà tặng |
| `overview` | 10 | Giới thiệu: chủ đầu tư, bàn giao, tiện ích, vị trí |
| `compare` | 8 | So sánh nhiều dự án trong một câu, cần đoạn của **cả hai** bên. Ví dụ "So sánh giá căn 2 ngủ The Beverly và The London" |
| `followup` | 8 | Câu ngắn chỉ hiểu được nhờ lịch sử chat. Ví dụ "Còn căn 3 ngủ thì sao?" sau một câu về The Beverly |
| `no_project` | 8 | Mô tả dự án nhưng không nêu tên. Ví dụ "Dự án nào có tháp đồng hồ làm biểu tượng?" |
| `paraphrase` | 6 | Cùng thông tin, diễn đạt khác tài liệu. Ví dụ "Mua The Palma xong bao giờ vào ở được?" |
| `typo` | 7 | Không dấu hoặc sai chính tả, như gõ trên điện thoại. Ví dụ "gia can 2 ngu the beverly" |
| `price_range` | 7 | Hỏi theo ngân sách, không nêu dự án. Ví dụ "Căn 2 ngủ dưới 4 tỷ có những dự án nào?" |
| `unanswerable` | 7 | Không có đáp án trong tài liệu (mỗi chủ đề đã grep để chắc là vắng). Ví dụ "Phí quản lý hàng tháng của The Beverly là bao nhiêu?" |
| `two_step` | 6 | Đoạn thứ hai chỉ tìm được sau khi đoạn đầu cho biết dự án. Ví dụ "Dự án có tháp đồng hồ biểu tượng thì vay 70% được ân hạn nợ gốc đến khi nào?" |

**Câu hỏi không gắn với dự án nào** (không truyền `project_id`), nên 17 dự án có tài liệu cùng khuôn mẫu phải cạnh tranh với nhau. Đây là trường hợp xấu nhất: production giới hạn phạm vi khi câu hỏi nêu đúng một dự án, nên con số bên dưới đánh giá thấp kết quả của câu một dự án và gần đúng với câu so sánh, không nêu tên hoặc theo ngân sách.

Câu `followup` được tìm bằng chuỗi mà production dựng (`agent_pipeline._retrieval_query` gộp lịch sử vào câu ngắn), không phải câu trần.

Ngoài ra `GOLDEN_CASES` trong cùng file có 8 ca cho lớp golden regression. Chúng giả lập retrieval nên không dùng cho phép đo ở đây.

## Golden dataset ghi gì

Mỗi câu hỏi ghi **đoạn tài liệu đúng** là một cặp:

- `relevant_doc`: một chuỗi con của tên tài liệu (với bộ mẫu, tên tài liệu là tên file không có đuôi).
- `relevant_text`: một cụm từ mà đoạn trả về phải chứa nguyên văn.

Một đoạn trả về được tính là **đúng** khi thỏa cả hai điều kiện. Nhờ vậy đoạn cùng khuôn mẫu của dự án khác không được tính, đoạn đúng tài liệu nhưng sai mục cũng không.

Các loại khó dùng thêm bốn trường (đều có mặc định, nên 25 câu gốc không đổi):

| Trường | Ý nghĩa |
| --- | --- |
| `also` | Các cặp bằng chứng khác. Câu so sánh và chuỗi hai bước cần cả hai cặp |
| `evidence_mode` | `"all"` (mặc định): phải tìm thấy mọi cặp. `"any"`: một cặp là đủ, dùng cho khoảng giá vì nhiều dự án cùng phù hợp |
| `history` | Các lượt chat trước câu hỏi, dạng (người gửi, nội dung) |
| `answerable` | `False` cho câu không có đáp án. Không có bằng chứng, được chấm bằng điểm của đoạn đầu tiên thay vì thứ hạng |

Ví dụ:

```python
RetrievalCase(
    "hai-au-early-payment",
    "Hải Âu thanh toán sớm 100% trong 15 ngày thì được chiết khấu bao nhiêu?",
    relevant_doc="Hai_Au_Bang_gia",
    relevant_text="8,5%",
    kind="policy",
)
RetrievalCase(                      # so sánh: cần đoạn của cả hai dự án
    "cmp-beverly-london-2br",
    "So sánh giá căn 2 ngủ The Beverly và The London",
    "The_Beverly_Bang_gia", "3,1 tỷ – 4,2 tỷ", "compare",
    also=(("The_London_Bang_gia", "3,7 tỷ – 4,1 tỷ"),),
)
RetrievalCase(                      # hỏi nối tiếp: có lịch sử chat
    "fu-beverly-3br",
    "Còn căn 3 ngủ thì sao?",
    "The_Beverly_Bang_gia", "5,3 tỷ – 6,5 tỷ", "followup",
    history=(
        ("customer", "Căn 2 ngủ The Beverly giá bao nhiêu?"),
        ("agent", "Dạ căn 2 ngủ The Beverly có giá từ 3,1 tỷ đến 4,2 tỷ ạ."),
    ),
)
RetrievalCase(                      # khoảng giá: một trong các dòng là đủ
    "pr-2br-under-4b",
    "Căn 2 ngủ dưới 4 tỷ có những dự án nào?",
    "The_Zenpark_Bang_gia", "3 tỷ – 3,5 tỷ", "price_range",
    also=(("The_Zurich_Bang_gia", "2,5 tỷ – 3,5 tỷ"), ...),
    evidence_mode="any",
)
```

Script **dừng ngay** nếu có cặp bằng chứng nào không khớp đoạn nào trong chỉ mục. Nhờ vậy lỗi gõ sai trong dataset không bị nhầm thành một lần retrieval trượt.

## Tập tài liệu được đo

Toàn bộ file `.docx` trong [seed-data/documents/internal](../seed-data/documents/internal) và [seed-data/documents/public](../seed-data/documents/public): 34 tài liệu (17 bảng giá và chính sách, 17 giới thiệu dự án), **136 đoạn** sau khi cắt bằng chunker của production (`chunk_sections`). Thư mục `conflict-demo` bị loại vì chứa phiên bản chồng chéo của tài liệu Beverly.

Các tài liệu có cấu trúc giống nhau giữa các dự án, chỉ khác số liệu. Vì thế đây là ca kiểm tra tốt cho các câu hỏi dựa vào con số và mã.

Mỗi chunk được embed qua đúng hàm production `texts_for_embedding`: có tiêu đề (tên tài liệu) thì embed "tiêu đề + nội dung" cho cả dense lẫn BM25, nhưng payload lưu nguyên nội dung gốc. Cờ `--no-header` tái hiện cách làm cũ.

Chỉ mục được dựng vào một collection tạm (`eval_retrieval`) trên Qdrant, tách khỏi dữ liệu thật, và bị xóa sau khi đo.

## Các cấu hình được so sánh

| Cấu hình | Cách hoạt động |
| --- | --- |
| dense only | Chỉ tìm theo vector ngữ nghĩa (bge-m3, 1024 chiều) |
| hybrid | Dense + BM25 (`Qdrant/bm25`), gộp bằng RRF |
| hybrid + Cohere rerank | Hybrid, rồi Cohere Rerank v3.5 sắp xếp lại ứng viên (đo với timeout 30 s: `-e COHERE_RERANK_TIMEOUT_SECONDS=30`) |
| hybrid + local rerank | Hybrid, rồi `BAAI/bge-reranker-v2-m3` chạy tự host qua text-embeddings-inference |

Mọi cấu hình đều gọi thẳng `rag_service.retrieve` thật với `top_k = 5`. Retriever lấy dư `top_k × 4 = 20` ứng viên trước khi rerank (`OVERFETCH_FACTOR`). Cờ `RERANK_ENABLED`, `RERANK_PROVIDER`, `HYBRID_SEARCH_ENABLED` do script tự đặt cho từng cấu hình, nên giá trị trong `.env` không ảnh hưởng.

## Đo cái gì và tính thế nào

Gọi `N = 75` là số câu **có đáp án** (7 câu không đáp án bị loại khỏi recall và MRR), `k = 5`.

**Rank của câu hỏi q** là vị trí (từ 1) của đoạn đúng đầu tiên trong `k` đoạn trả về, hoặc `0` nếu không có đoạn nào đúng.

**recall@k**: tỷ lệ câu hỏi có ít nhất một đoạn đúng trong top k.

```
recall@k = (1/N) × Σ 1[rank_q > 0]
```

**complete@k**: tỷ lệ câu hỏi mà top k chứa **mọi** đoạn đáp án cần. Câu so sánh cần cả hai bên, chuỗi hai bước cần cả hai bước (`evidence_mode="all"`); câu khoảng giá chỉ cần một dòng (`"any"`). Với câu một đoạn thì bằng recall@k. Chỉ số này lộ ra chỗ recall che đi: tìm thấy một nửa bằng chứng vẫn tính là "có".

**MRR** (mean reciprocal rank): trung bình nghịch đảo thứ hạng của đoạn đúng đầu tiên. Đoạn đúng xếp càng cao thì điểm càng gần 1, không có thì tính 0.

```
MRR = (1/N) × Σ (1 / rank_q)        (rank_q = 0 thì số hạng là 0)
```

Ví dụ: ba câu có rank 1, 2 và không tìm thấy thì MRR = (1 + 0,5 + 0) / 3 = 0,5.

**Độ trễ p50 và p95**: thời gian của một lần gọi `retrieve` (nhúng câu hỏi + Qdrant + rerank, **không** gồm LLM). Mẫu được sắp tăng dần, lấy phần tử ở chỉ số `round(p/100 × (n − 1))`. Bộ nhớ đệm embedding của câu hỏi được xóa trước mỗi lần gọi để không đo thấp hơn thực tế. Với ít mẫu, p95 gần với giá trị lớn nhất.

**Điểm top-1 và AUC** (câu không đáp án): lấy điểm `score` của đoạn đầu tiên cho từng câu, rồi AUC = xác suất điểm của một câu có đáp án cao hơn điểm của một câu không có đáp án (hòa tính 0,5). 0,5 là không phân biệt được, 1,0 là một ngưỡng tách hoàn toàn. Điểm là của reranker khi bật rerank, ngược lại là điểm hợp nhất của retriever, nên chỉ so được giữa các dòng cùng thang.

**Fell back** (chỉ với rerank): số lần gọi mà provider lỗi (quá thời gian, hết quota, server tắt) nên hệ thống rơi về heuristic. Nếu khác 0 thì điểm của dòng đó trộn kết quả có rerank và không có rerank, nên không đáng tin.

### Quy tắc giữ hay bỏ rerank

Script áp dụng quy tắc này (hằng số `MIN_MRR_GAIN`, `RETRIEVAL_BUDGET_SHARE` trong `scripts/eval_retrieval.py`):

1. Không có lần gọi nào rơi về heuristic.
2. MRR tăng ít nhất **+0,05** so với hybrid thuần.
3. p95 của retrieval không quá **50%** của `chat_latency_budget_seconds` (5,0 giây, tức 2,5 giây), để dành phần còn lại cho LLM và bước kiểm chứng.

Đạt cả ba thì KEEP. Có tăng rõ nhưng chậm thì TOO SLOW. Không tăng đủ thì DROP. Có lần rơi về heuristic thì INCONCLUSIVE.

## Chạy đo

Cần Qdrant và server embedding bge-m3 (`docker compose up -d`). Lệnh dưới chạy trong image backend, trên mạng của compose:

```bash
MSYS_NO_PATHCONV=1 docker run --rm --entrypoint sh --network p-160_default \
  -v "C:/PKDUY/Github/P-160:/app" -w /app \
  -e QDRANT_URL=http://qdrant:6333 -e QDRANT_TIMEOUT_SECONDS=60 \
  -e EMBEDDING_PROVIDER=local -e EMBEDDING_MODEL=BAAI/bge-m3 -e EMBEDDING_DIMENSIONS=1024 \
  -e EMBEDDING_BASE_URL=http://embeddings:80/v1 \
  p-160-backend:latest -c "python scripts/eval_retrieval.py --phase 1 --cohere-interval 6.5"
```

`COHERE_API_KEY` được đọc từ `.env`. Key dùng thử của Cohere giới hạn 10 lần gọi mỗi phút, nên `--cohere-interval 6.5` giãn các lần gọi ra.

### Vì sao chia hai giai đoạn

Server embedding bge-m3 (khoảng 4-6 GB) và server reranker bge-reranker-v2-m3 (khoảng 3-6 GB) cùng chạy sẽ vượt RAM của Docker trên máy 15 GB. Vì vậy chạy lần lượt:

| Giai đoạn | Bật | Làm gì |
| --- | --- | --- |
| `--phase 1` | embeddings (reranker tắt) | Dựng chỉ mục, đo dense, hybrid, Cohere. Lưu vector của từng câu hỏi và thời gian nhúng vào `eval/results/.cache/` (không commit). Giữ lại chỉ mục |
| `--phase 2` | reranker (embeddings tắt) | Đo reranker local với các vector đã lưu, xóa chỉ mục khi xong, ghi báo cáo đầy đủ |
| `--phase index` | embeddings | Dựng lại chỉ mục nếu mất (không đụng kết quả giai đoạn 1) |
| (mặc định `all`) | cả hai | Chạy một mạch, dùng khi máy đủ RAM |

Ở giai đoạn 2, mỗi độ trễ được **cộng lại thời gian nhúng của đúng câu hỏi đó** đo ở giai đoạn 1, nên các dòng vẫn so sánh được với nhau. Báo cáo có ghi chú điều này.

Bật reranker local:

```bash
docker compose --profile reranker up -d reranker     # cổng 8082, cần khoảng 3-6 GB RAM
docker compose stop embeddings                       # nhường RAM
```

Chạy giai đoạn 2:

```bash
... -e RERANK_BASE_URL=http://reranker:80 \
  p-160-backend:latest -c "python scripts/eval_retrieval.py --phase 2 --repeats 1 --rerank-timeout 300"
```

`--rerank-timeout` cho phép vượt giới hạn 60 giây của cấu hình production, vì server CPU chậm cần thời gian dài mới đo được. Kết quả ghi vào `eval/results/retrieval_eval.md` và `retrieval_eval.json`.

## Kết quả

Lần chạy ngày 2026-12-09: embedding `BAAI/bge-m3`, 82 câu hỏi (75 có đáp án, 7 không), 136 đoạn, top_k = 5. Cohere chạy với timeout 30 s (xem lưu ý về độ trễ bên dưới). Báo cáo gốc: [retrieval_eval.md](../eval/results/retrieval_eval.md) (có tiêu đề chunk) và [retrieval_eval_no_header.md](../eval/results/retrieval_eval_no_header.md) (không có, tức cách làm trước đây).

### Tiêu đề trong chunk: trước và sau

Cùng 82 câu, cùng chỉ mục, chỉ khác việc mỗi chunk có được gắn tên tài liệu khi embed hay không (`--no-header`):

| Cấu hình | recall@5 | complete@5 | MRR |
| --- | --- | --- | --- |
| dense, không tiêu đề | 0,747 | 0,720 | 0,644 |
| dense, **có tiêu đề** | 0,907 | 0,893 | 0,755 |
| hybrid, không tiêu đề | 0,827 | 0,773 | 0,707 |
| hybrid, **có tiêu đề** | **0,947** | **0,893** | **0,821** |
| hybrid + Cohere, không tiêu đề | 0,907 | 0,853 | 0,783 |
| hybrid + Cohere, **có tiêu đề** | 0,880 | 0,827 | 0,768 |

Với hybrid, tiêu đề nâng recall@5 thêm 0,12, complete@5 thêm 0,12 và MRR thêm 0,11, không tốn độ trễ (p95 0,11 s). Một đoạn nằm giữa bảng giá không nhắc tên dự án, nên trước đây 17 khuôn mẫu giống nhau không phân biệt được. Tiêu đề trả lại tên dự án cho từng đoạn, cho cả dense lẫn BM25.

MRR của hybrid theo loại câu (không tiêu đề → có tiêu đề):

| Loại | MRR | complete@5 |
| --- | --- | --- |
| `paraphrase` | 0,33 → 0,78 | 0,33 → 1,00 |
| `policy` | 0,70 → 0,95 | 0,80 → 1,00 |
| `compare` | 0,73 → 0,94 | 0,62 → 0,88 |
| `followup` | 0,75 → 0,92 | 0,75 → 1,00 |
| `typo` | 0,55 → 0,69 | 0,71 → 0,86 |
| `price_range` | 0,55 → 0,66 | 1,00 → 1,00 |
| `no_project` | 0,88 → **0,65** | 1,00 → **0,88** |
| `two_step` | 0,58 → 0,58 | 0,33 → **0,17** |

Hai loại không được lợi:

- **`no_project` giảm.** Khi câu hỏi mô tả đặc điểm mà không nêu tên ("chung cư nào có bể bơi 50m"), tên tài liệu lặp lại ở mọi đoạn là nhiễu, không phải tín hiệu. `np-pool-50m` mất đoạn đúng khỏi top 5. Đây là cái giá thật của tiêu đề.
- **`two_step` không đổi.** Câu cần hai đoạn từ hai tài liệu khác nhau (giới thiệu rồi bảng giá). Một lần truy vấn gần như không bao giờ mang về cả hai: complete@5 chỉ 0,17. Đây là chỗ query decomposition hoặc truy vấn hai bước có thể giúp, chưa được thử.

### Tổng hợp (có tiêu đề)

| Cấu hình | recall@5 | complete@5 | MRR | p50 (s) | p95 (s) | Số lần gọi | Rơi về heuristic |
| --- | --- | --- | --- | --- | --- | --- | --- |
| dense only | 0,907 | 0,893 | 0,755 | 0,081 | 0,118 | 246 | - |
| hybrid (dense + BM25, RRF) | 0,947 | 0,893 | 0,821 | 0,080 | 0,111 | 246 | - |
| hybrid + Cohere rerank | 0,880 | 0,827 | 0,768 | 0,694 | 2,786 | 82 | 0 |

`complete@5` đòi mọi đoạn mà đáp án cần (cả hai bên của câu so sánh, cả hai bước của chuỗi; một dòng với khoảng giá). Với câu một đoạn thì bằng recall.

### Cohere sau khi có tiêu đề

Cohere không còn lợi. Không tiêu đề, Cohere nâng hybrid từ MRR 0,707 lên 0,783 (+0,076) và recall từ 0,827 lên 0,907. Có tiêu đề, hybrid đã đạt 0,821 và Cohere **làm giảm** xuống 0,768 (−0,053), recall giảm 0,067. Tiêu đề đã làm phần việc mà rerank từng làm hộ, tức là phân biệt dự án.

Cohere kéo xuống chủ yếu ở các câu mà đáp án là một dòng ngắn trong bảng hoặc chính sách: `beverly-loan` (rank 1 → không có), `fu-palma-developer`, `fu-beverly-discount`, `ty-haiau-deposit`, `pp-saobien-lump-sum` (đều từ top 5 thành không có). Nó giúp ở câu `no_project`, `price_range` và `two_step`: `ts-pool-50m-discount`, `ts-capitaland-handover` (từ không có thành rank 1), `np-clock-tower`, `pr-studio-1-5b`.

Mẫu vẫn nhỏ (82 câu, 18 câu Cohere tệ hơn hybrid, 14 câu tốt hơn), nên đây là xu hướng, không phải kết luận chắc.

**Độ trễ Cohere.** p95 là 2,79 s, vượt nhiều so với 0,89 s ở lần không tiêu đề: một vài lần gọi chậm đột biến do mạng. Timeout Cohere của production mặc định 1,5 s (`COHERE_RERANK_TIMEOUT_SECONDS`), và lần chạy đầu với timeout đó có 3 trên 82 lần quá hạn, rơi về heuristic. Nghĩa là ở production, rerank sẽ đôi khi bị bỏ qua thay vì làm chậm chat.

### Câu không có đáp án

Điểm của đoạn đầu tiên có tách được câu có đáp án khỏi câu không có không? AUC là xác suất một câu có đáp án có điểm top-1 cao hơn một câu không có (0,5 = không phân biệt, 1,0 = một ngưỡng tách được hoàn toàn).

| Cấu hình | top-1 (có đáp án) | top-1 (không có) | AUC |
| --- | --- | --- | --- |
| dense only | 0,814 | 0,801 | 0,610 |
| hybrid | 0,776 | 0,676 | 0,677 |
| hybrid + Cohere | 0,651 | 0,442 | 0,779 |

Điểm của hybrid và dense gần như không phân biệt được (0,61 đến 0,68), nên không thể dựa vào ngưỡng điểm retrieval để từ chối. Điểm Cohere tách tốt hơn (0,78) nhưng không đủ tin cậy: câu "Vinhomes Smart City có chiết khấu gì" đạt 0,62 vì khớp từ "chiết khấu", trong khi 34 trong 75 câu có đáp án có điểm top-1 thấp hơn mức đó (thấp nhất 0,08). Việc từ chối vẫn phải dựa vào bước kiểm chứng sau LLM, không phải ngưỡng retrieval.

### Phép đo cũ (25 câu gốc, không tiêu đề) để tham khảo

| Cấu hình | recall@5 | MRR | p95 (s) |
| --- | --- | --- | --- |
| hybrid | 0,920 | 0,840 | 0,113 |
| hybrid + Cohere | 1,000 | 0,824 | 1,286 |
| hybrid + bge-reranker-v2-m3 (local, CPU) | 0,960 | 0,893 | 53,576 |

Bộ 25 câu này quá dễ: hybrid đã đạt 0,92, nên không lộ ra điểm yếu về tên dự án. Reranker local chưa được đo lại trên bộ mới vì quá chậm trên CPU (xem bên dưới) và server của nó đã tắt.

### Hệ quả cho cấu hình

- **Tiêu đề chunk** (`CHUNK_CONTEXT_HEADER_ENABLED`) là cải thiện lớn nhất khi chưa có bộ lọc theo dự án. Sau phần "Kết hợp tiêu đề, lọc theo dự án..." bên dưới, mặc định đã chuyển sang **tắt** và dùng bộ lọc `project_id`; tùy chọn vẫn còn cho collection có tài liệu chưa gắn dự án (đổi thì chạy `scripts/reindex_documents.py`).
- Hybrid nên luôn bật.
- Rerank bằng model local trên CPU không dùng được trong luồng chat (p95 53,6 s trên 25 câu gốc).
- **Cohere cần được xem lại.** Trên bộ mới, có tiêu đề, Cohere không đạt quy tắc giữ (MRR −0,053) và làm giảm recall. Quyết định trước đó (giữ Cohere vì recall@5 tăng từ 0,92 lên 1,00) dựa trên bộ 25 câu không tiêu đề và không còn đúng trên dữ liệu mới. Bài học: nếu tắt Cohere thì mất lợi ở `no_project`, `price_range` và `two_step`; nếu giữ thì mất ở câu một dòng ngắn. Đề xuất: đo lại trên tài liệu thật trước khi quyết định, và cân nhắc chỉ rerank khi không có dự án nào được nêu tên (vì đó là chỗ nó có lợi). Cấu hình hiện tại **chưa bị đổi**. Phần "Kết hợp tiêu đề, lọc theo dự án, Cohere và tách câu" bên dưới cho thấy Cohere hết gây hại khi đi sau bộ lọc theo dự án.

## Kết hợp tiêu đề, lọc theo dự án, Cohere và tách câu

Hai kết quả ở trên kéo ngược nhau: tiêu đề chunk giúp câu có nêu dự án nhưng hại câu không nêu, còn Cohere giúp câu không nêu tên nhưng hại câu mà đáp án là một dòng ngắn. [scripts/eval_retrieval_routing.py](../scripts/eval_retrieval_routing.py) đo các cách kết hợp theo **câu hỏi có nêu dự án hay không**, trên hai chỉ mục (có và không tiêu đề, cả hai có `project_id`). Tên dự án được nhận diện như `_scope_resolve` của production: bỏ dấu, nếu không có thì tìm trong lịch sử chat. Báo cáo gốc: [retrieval_routing.md](../eval/results/retrieval_routing.md).

Trong 75 câu có đáp án, 52 câu nêu dự án và 23 câu không nêu.

### Câu hỏi 1: lọc bằng metadata thay vì thêm tên vào chunk

Hybrid, top_k = 5 (recall@5 / complete@5 / MRR):

| Chiến lược | recall@5 | complete@5 | MRR |
| --- | --- | --- | --- |
| mở, không tiêu đề (trước đây) | 0,83 | 0,77 | 0,72 |
| mở, có tiêu đề (hiện tại) | 0,95 | 0,89 | 0,81 |
| lọc khi nêu đúng 1 dự án, không tiêu đề (production hiện nay) | 0,93 | 0,88 | 0,76 |
| lọc mọi dự án được nêu (`project_ids`), không tiêu đề | 0,93 | 0,91 | 0,76 |
| như trên nhưng tách từng dự án rồi xen kẽ kết quả (`split`) | 0,93 | 0,91 | 0,78 |
| `split` + Cohere **chỉ khi câu không nêu dự án** | 0,96 | 0,92 | 0,85 |
| `split` + Cohere **cho mọi câu** | **0,99** | **0,93** | **0,88** |
| (so sánh) mở, có tiêu đề + Cohere cho mọi câu | 0,88 | 0,83 | 0,77 |

MRR dao động khoảng ±0,03 giữa các lần chạy lặp (điểm gần hòa nên thứ hạng đổi theo sai số nhúng), nhất là ở các loại chỉ 5 đến 8 câu. Dựa vào recall và complete thì chắc hơn.

Kết luận:

- **Lọc metadata tốt ngang tiêu đề về độ đầy đủ** (complete@5 0,91 so với 0,89) và không làm nhiễu câu không nêu tên (`no_project` MRR 0,94 so với 0,67). Nhưng thứ hạng trong tài liệu kém hơn tiêu đề (MRR 0,78 so với 0,81 đến 0,83): `paraphrase` 0,59 so với 0,92 và `policy` 0,83 so với 0,95. Phỏng đoán chưa kiểm: tiêu đề còn chứa loại tài liệu ("Bang gia và chinh sach", "Gioi thieu du an"), giúp xếp đúng loại, không chỉ đúng dự án.
- **Khi đã lọc, tiêu đề không còn đóng góp gì mới**: tiêu đề cộng lọc (0,95 / 0,89 / 0,82) bằng tiêu đề không lọc.
- **Production hiện chỉ lọc khi câu nêu đúng một dự án.** Câu so sánh nhiều dự án rơi về tìm kiếm mở, dù `_scope_resolve` đã biết các dự án (`resolved_project_ids`). Truyền chúng vào `retrieve(project_ids=...)` nâng `compare` complete@5 từ 0,62 lên 0,88, và `split` giữ cả hai bên không bị một dự án chiếm hết.
- **Cohere hết gây hại khi đi sau bộ lọc.** Trước đây Cohere hại vì ứng viên đến từ nhiều dự án; sau lọc, nó sắp xếp lại toàn bộ chunk của dự án đó (khoảng 8 chunk, nằm trọn trong 20 ứng viên) nên các câu một dòng ngắn không còn bị đẩy ra: `policy` MRR 0,83 → 0,95, `paraphrase` 0,59 → 0,65. Cohere đọc nội dung gốc, không đọc tiêu đề, nên tiêu đề cũng không giúp gì ở bước này.
- **Cohere chỉ khi không nêu dự án** (0,96 / 0,92 / 0,85) tốt hơn không dùng, nhưng kém Cohere cho mọi câu, nên không cần định tuyến phức tạp đó.

Cấu hình tốt nhất đo được: **lọc theo mọi dự án được nêu (tách từng dự án khi có từ hai dự án), không tiêu đề, Cohere cho mọi câu.** Nó hơn cấu hình production hiện tại (tiêu đề + tìm mở + Cohere, 0,88 / 0,83 / 0,77) ở cả ba chỉ số.

Điều kiện và rủi ro:

- Cách này phụ thuộc vào việc tài liệu có `project_id` đúng và tên dự án được nhận ra. Trong thí nghiệm bảng alias là hoàn hảo; câu gõ sai như "Beverlly" không nhận ra nên rơi về tìm mở không tiêu đề (`typo` 0,62 so với 0,69 khi có tiêu đề). Tài liệu chưa gán dự án cũng không lọc được.
- Mẫu nhỏ, và Cohere ở đây không có lần nào rơi về heuristic (timeout 30 s). Với timeout production 1,5 s thì sẽ có.

### Câu hỏi 2: tách câu hỏi nhiều bước (query decomposition)

Cài đặt trong production: [query_planner.py](../backend/services/chat/query_planner.py) (một lần gọi LLM qua `llm_router`, ở đây là OpenAI `gpt-4o-mini`) và `rag_service.retrieve_hops`. Chỉ áp dụng cho câu **không nêu dự án** (câu nêu dự án đã được lọc thẳng). Hai cách:

- **Song song**: mỗi bước truy vấn độc lập rồi xen kẽ kết quả.
- **Chuỗi phụ thuộc (multi-hop)**: bước 1 tìm dự án (ví dụ "dự án nào có tháp đồng hồ"), lấy `project_id` của đoạn đứng đầu, rồi bước 2 chỉ tìm trong dự án đó.

Kế hoạch do LLM thật sinh ra, không viết tay. Báo cáo gốc: [retrieval_decomposition.md](../eval/results/retrieval_decomposition.md).

| Cách (6 câu `two_step`) | complete@5 | MRR |
| --- | --- | --- |
| một truy vấn, không tách | 0,33 | 0,58 |
| tách song song | 0,50 | 0,89 |
| **chuỗi phụ thuộc** | **1,00** | 0,89 |

Toàn bộ 75 câu (lọc nhiều dự án, không tiêu đề, không Cohere): chuỗi phụ thuộc có cổng `needs_planning` đạt recall 0,96, complete 0,96, MRR 0,77, so với 0,93 / 0,91 / 0,76 khi không tách. Mức tăng complete (+0,05) đến hoàn toàn từ `two_step`; các loại khác không đổi về recall và complete (MRR các loại nhỏ dao động theo nhiễu như đã nói ở trên).

Tách song song chỉ giúp một nửa: bước 2 ("vay 70% ân hạn đến khi nào") không có tên dự án nên lại lấy đoạn của dự án khác. Chuỗi phụ thuộc truyền tên dự án sang bước sau bằng bộ lọc nên giải quyết được cả 6 câu.

**LLM có tách nhầm không?** Trong số câu không nêu dự án, LLM chỉ tách đúng 6 câu `two_step` (6/6) và giữ nguyên `no_project` (0/8 bị tách), `price_range` (0/7), `typo` (0/7), `paraphrase` (0/6) và câu không có đáp án (0/7). Đây là những câu mà production sẽ thật sự gọi bộ tách. Các câu có nêu dự án (như 8/8 câu `compare`) cũng bị tách khi ép gọi, nhưng production không gọi bộ tách cho chúng.

**Chi phí.**

- Mỗi lần lập kế hoạch tốn p50 1,16 s, p95 1,90 s (82 lần gọi). Bước 2 phải đợi bước 1 nên không chạy song song được.
- **Cổng `needs_planning`** (câu đủ dài và có từ nối " thì ", " và ", " rồi ", " sau đó", " đồng thời"). Bản đầu còn tính dấu phẩy và dấu chấm phẩy, nhưng dấu phẩy là dấu thập phân trong "2,5 tỷ" và chỉ là chỗ ngắt trong "Mình có khoảng 5 tỷ, mua được căn nào?", nên câu khoảng giá bị gọi LLM oan. Sau khi bỏ, số câu qua cổng theo loại (82 câu, không tốn LLM): `price_range` **0/7** (trước 2/7), câu không có đáp án 1/7 (trước 2/7), `two_step` 5/6, `typo` 0/7, `no_project` 0/8. Trong số câu mà production thật sự gọi cổng (không nêu dự án), chỉ còn 1 lần gọi LLM thừa. Câu `ts-masterise-2br-price` ("Dự án của Masterise Homes có căn 2PN giá bao nhiêu?") không có từ nối nên bị cổng chặn, nhưng vẫn đủ nhờ tìm thường.
- **Bước đầu không qua Cohere.** Bước 1 chỉ cần tên dự án để lọc bước 2, nên `retrieve_hops` gọi `retrieve(..., rerank=False)` cho nó (xếp hạng bằng heuristic, không tính là lỗi Cohere). Chỉ các bước sau, đã lọc theo dự án nên chỉ rerank khoảng 8 đoạn, mới qua Cohere.

Độ trễ của giai đoạn retrieval trên 6 câu `two_step` (mỗi câu chạy 2 lần, Cohere bật với timeout 1,5 s của production, giãn cách để key trial không bị giới hạn; báo cáo gốc: [retrieval_latency.md](../eval/results/retrieval_latency.md)):

| Đường đi | p50 (s) | p95 (s) | LLM lập kế hoạch (s) | complete@5 | MRR | Cohere lỗi |
| --- | --- | --- | --- | --- | --- | --- |
| một lần tìm, có Cohere (không tách) | 0,66 | 0,88 | 0 | 3/6 | 1,00 | 0 |
| tách, Cohere ở mọi bước (cách cũ) | 2,73 | 3,18 | 1,42 | 6/6 | 1,00 | 0 |
| **tách, bước đầu không qua Cohere** | **1,94** | **2,62** | 1,25 | 6/6 | 0,89 | 0 |

Bỏ Cohere ở bước đầu giảm khoảng 0,8 s ở p50 (2,73 → 1,94 s) và 0,6 s ở p95, không mất complete@5. Đổi lại MRR giảm 1,00 → 0,89 (một câu trong 6 có đoạn đúng tụt hạng, mẫu quá nhỏ để kết luận chắc). Phần còn lại của chi phí là lần gọi LLM (khoảng 1,3 s); một câu hai bước vẫn tốn thêm khoảng 1,3 s so với tìm thường, và p95 2,6 s vẫn vượt ngân sách 2,5 s của retrieval trong 5 s của chat một chút. Chỉ 10/12 lượt được tách (một câu bị cổng chặn). Câu không được tách không tốn thêm gì, vì cổng chạy trước khi gọi LLM.
- Chỉ 6 câu `two_step` trên 82: không biết tỷ lệ câu hai bước trong lưu lượng thật, nên chưa biết lợi có bù được chi phí không.

Vì thế `QUERY_DECOMPOSITION_ENABLED` **mặc định tắt** (chi phí đã giảm, nhưng chưa có số liệu lưu lượng thật để quyết định bật). Bật bằng biến môi trường hoặc trong trang admin (nhóm "Tách câu hỏi nhiều bước"; timeout mặc định 3 s). Khi LLM lỗi, hết quota hoặc trả kế hoạch không dùng được, câu hỏi được tìm như bình thường.

### Đã áp dụng vào production

1. **Nhiều dự án**: khi câu hỏi nêu từ hai đến ba dự án, `agent_pipeline._retrieve_documents` tìm riêng từng dự án (đã lọc `project_id`, kèm dự án con) bằng `rag_service.retrieve_per_project`, rồi xen kẽ kết quả để mỗi bên giữ đoạn tốt nhất của mình. Nhiều hơn ba dự án thì dùng một lần tìm lọc theo tất cả. Nếu bộ lọc không ra kết quả nào (tài liệu chưa gắn dự án) thì tìm mở như trước. Chạy hàm thật trên 8 câu `compare` cho 7/8 câu đủ cả hai bên, so với 5/8 khi tìm mở.
2. **Tiêu đề chunk mặc định tắt** (`chunk_context_header_enabled = False`). Cohere vẫn bật (`RERANK_ENABLED=true`, `RERANK_PROVIDER=cohere` trong `render.yaml`), cho mọi câu.
   - Collection đã có dữ liệu cần `scripts/reindex_documents.py` để bỏ tiêu đề khỏi vector. Hiện DB chưa có tài liệu nào nên chưa có gì để nạp lại.
   - `scripts/eval_retrieval.py` vẫn mặc định bật tiêu đề (cờ `--no-header` để tắt) để các bảng ở trên so sánh được với nhau, khác với mặc định production.

3. **Tách câu hỏi nhiều bước**: đã cài (`query_planner`, `retrieve_hops`) nhưng tắt mặc định, xem phần Câu hỏi 2 ở trên.

### Còn lại

- Quyết định có bật tách câu hỏi hay không, sau khi biết tỷ lệ câu hai bước trong lưu lượng thật. Hai việc giảm chi phí (bỏ Cohere ở bước đầu, siết cổng để câu khoảng giá không gọi LLM) đã làm; còn lại là lần gọi LLM khoảng 1,3 s.
- Đo lại cấu hình mới (lọc + Cohere, không tiêu đề) trên tài liệu thật, và với timeout Cohere 1,5 s của production.

## Hạn chế

- Mẫu nhỏ (82 câu, 136 đoạn): chênh lệch vài câu nằm trong nhiễu. Mỗi loại chỉ có 5 đến 10 câu, nên số theo loại là gợi ý, không phải kết luận.
- Câu hỏi và đáp án đều do người viết dựa trên tài liệu mẫu, và câu khó mới được viết sau khi đã biết hệ thống trượt ở đâu. Chúng đo đúng những điểm yếu đó, nhưng chưa phải câu hỏi thật của khách. Nên bổ sung bằng log hội thoại thật.
- Tài liệu mẫu ngắn và cùng khuôn mẫu, nên số liệu không đại diện cho tài liệu thật dài và lộn xộn hơn.
- Câu hỏi không được giới hạn theo dự án (xem phần Bộ câu hỏi), nên đây là mốc xấu nhất cho câu một dự án.
- Độ trễ đo trên một máy, không có tải đồng thời, và độ trễ Cohere phụ thuộc mạng.
- Chỉ đo bước tìm đoạn. Câu trả lời cuối còn phụ thuộc vào LLM và bước kiểm chứng, được đo ở các lớp khác (bảng đầu tài liệu).
