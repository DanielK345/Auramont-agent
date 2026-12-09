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

**25 câu hỏi retrieval**, định nghĩa trong [eval/golden_dataset.py](../eval/golden_dataset.py) dưới tên `RETRIEVAL_CASES` (kiểu `RetrievalCase`). Chia theo loại câu hỏi:

| Loại | Số câu | Ý nghĩa |
| --- | --- | --- |
| `price` | 5 | Giá và diện tích theo loại căn, phụ thuộc vào con số và mã căn (2PN, 3PN, studio) |
| `policy` | 10 | Chính sách bán hàng: chiết khấu, vay, đợt thanh toán, quà tặng |
| `overview` | 10 | Thông tin giới thiệu: chủ đầu tư, bàn giao, tiện ích, vị trí |

Câu hỏi trải trên 6 dự án (The Palma, Hải Âu, shop HA08, The Beverly, The Zurich, The Pavilion). **Câu hỏi không gắn với dự án nào** (không truyền `project_id`), nên 17 dự án có tài liệu cùng khuôn mẫu phải cạnh tranh với nhau. Đây là tình huống khó có chủ đích.

Ngoài ra `GOLDEN_CASES` trong cùng file có 8 ca cho lớp golden regression. Chúng giả lập retrieval nên không dùng cho phép đo ở đây.

## Golden dataset ghi gì

Mỗi câu hỏi ghi **đoạn tài liệu đúng** bằng hai trường:

- `relevant_doc`: một chuỗi con của tên tài liệu (với bộ mẫu, tên tài liệu là tên file không có đuôi).
- `relevant_text`: một cụm từ mà đoạn trả về phải chứa nguyên văn.

Một đoạn trả về được tính là **đúng** khi thỏa cả hai điều kiện. Nhờ vậy đoạn cùng khuôn mẫu của dự án khác không được tính, đoạn đúng tài liệu nhưng sai mục cũng không.

Ví dụ:

```python
RetrievalCase(
    "hai-au-early-payment",
    "Hải Âu thanh toán sớm 100% trong 15 ngày thì được chiết khấu bao nhiêu?",
    relevant_doc="Hai_Au_Bang_gia",
    relevant_text="8,5%",
    kind="policy",
)
RetrievalCase(
    "beverly-early-bird",
    "Early Bird của The Beverly chiết khấu bao nhiêu và cho bao nhiêu căn đầu tiên?",
    relevant_doc="The_Beverly_Bang_gia",
    relevant_text="Early Bird chiết khấu 4% cho 150 căn đầu tiên",
    kind="policy",
)
RetrievalCase(
    "pavilion-p4-floors",
    "Tòa P4 The Pavilion có bao nhiêu tầng nổi và tầng hầm?",
    relevant_doc="The_Pavilion_Gioi_thieu",
    relevant_text="30 tầng nổi và 2 tầng hầm",
    kind="overview",
)
```

Script **dừng ngay** nếu có câu hỏi nào không có đoạn nào trong chỉ mục thỏa cả hai điều kiện. Nhờ vậy lỗi gõ sai trong dataset không bị nhầm thành một lần retrieval trượt.

## Tập tài liệu được đo

Toàn bộ file `.docx` trong [seed-data/documents/internal](../seed-data/documents/internal) và [seed-data/documents/public](../seed-data/documents/public): 34 tài liệu (17 bảng giá và chính sách, 17 giới thiệu dự án), **136 đoạn** sau khi cắt bằng chunker của production (`chunk_sections`). Thư mục `conflict-demo` bị loại vì chứa phiên bản chồng chéo của tài liệu Beverly.

Các tài liệu có cấu trúc giống nhau giữa các dự án, chỉ khác số liệu. Vì thế đây là ca kiểm tra tốt cho các câu hỏi dựa vào con số và mã.

Chỉ mục được dựng vào một collection tạm (`eval_retrieval`) trên Qdrant, tách khỏi dữ liệu thật, và bị xóa sau khi đo.

## Các cấu hình được so sánh

| Cấu hình | Cách hoạt động |
| --- | --- |
| dense only | Chỉ tìm theo vector ngữ nghĩa (bge-m3, 1024 chiều) |
| hybrid | Dense + BM25 (`Qdrant/bm25`), gộp bằng RRF |
| hybrid + Cohere rerank | Hybrid, rồi Cohere Rerank v3.5 sắp xếp lại ứng viên |
| hybrid + local rerank | Hybrid, rồi `BAAI/bge-reranker-v2-m3` chạy tự host qua text-embeddings-inference |

Mọi cấu hình đều gọi thẳng `rag_service.retrieve` thật với `top_k = 5`. Retriever lấy dư `top_k × 4 = 20` ứng viên trước khi rerank (`OVERFETCH_FACTOR`). Cờ `RERANK_ENABLED`, `RERANK_PROVIDER`, `HYBRID_SEARCH_ENABLED` do script tự đặt cho từng cấu hình, nên giá trị trong `.env` không ảnh hưởng.

## Đo cái gì và tính thế nào

Gọi `N = 25` là số câu hỏi, `k = 5`.

**Rank của câu hỏi q** là vị trí (từ 1) của đoạn đúng đầu tiên trong `k` đoạn trả về, hoặc `0` nếu không có đoạn nào đúng.

**recall@k**: tỷ lệ câu hỏi có ít nhất một đoạn đúng trong top k.

```
recall@k = (1/N) × Σ 1[rank_q > 0]
```

**MRR** (mean reciprocal rank): trung bình nghịch đảo thứ hạng của đoạn đúng đầu tiên. Đoạn đúng xếp càng cao thì điểm càng gần 1, không có thì tính 0.

```
MRR = (1/N) × Σ (1 / rank_q)        (rank_q = 0 thì số hạng là 0)
```

Ví dụ: ba câu có rank 1, 2 và không tìm thấy thì MRR = (1 + 0,5 + 0) / 3 = 0,5.

**Độ trễ p50 và p95**: thời gian của một lần gọi `retrieve` (nhúng câu hỏi + Qdrant + rerank, **không** gồm LLM). Mẫu được sắp tăng dần, lấy phần tử ở chỉ số `round(p/100 × (n − 1))`. Bộ nhớ đệm embedding của câu hỏi được xóa trước mỗi lần gọi để không đo thấp hơn thực tế. Với ít mẫu (25 mẫu), p95 gần với giá trị lớn nhất.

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

Lần chạy ngày 2026-12-09: embedding `BAAI/bge-m3`, 25 câu hỏi, 136 đoạn, top_k = 5.

| Cấu hình | recall@5 | MRR | p50 (s) | p95 (s) | Số lần gọi | Rơi về heuristic |
| --- | --- | --- | --- | --- | --- | --- |
| dense only | 0,880 | 0,753 | 0,096 | 0,189 | 75 | - |
| hybrid (dense + BM25, RRF) | 0,920 | 0,840 | 0,085 | 0,113 | 75 | - |
| hybrid + Cohere rerank | 1,000 | 0,824 | 0,745 | 1,286 | 25 | 0 |
| hybrid + local bge-reranker-v2-m3 | 0,960 | 0,893 | 42,328 | 53,576 | 25 | 0 |

MRR theo loại câu hỏi:

| Cấu hình | overview | policy | price |
| --- | --- | --- | --- |
| dense only | 0,900 | 0,483 | 1,000 |
| hybrid | 0,950 | 0,700 | 0,900 |
| hybrid + Cohere rerank | 0,933 | 0,707 | 0,840 |
| hybrid + local bge-reranker-v2-m3 | 0,950 | 0,883 | 0,800 |

Độ trễ của reranker local gồm cả thời gian nhúng câu hỏi lưu từ giai đoạn 1 (xem phần giai đoạn ở trên). Cả 25 lần gọi đều có rerank thật, không lần nào rơi về heuristic. Máy đo: CPU 16 luồng, Docker được cấp khoảng 10 GB RAM, không GPU.

### Kết luận theo quy tắc

| Reranker | Chênh so với hybrid | Phán quyết |
| --- | --- | --- |
| Cohere Rerank v3.5 | MRR −0,016, recall@5 +0,080, p95 1,29 s | **DROP**: MRR không tăng, không đạt ngưỡng +0,05 |
| bge-reranker-v2-m3 (local, CPU) | MRR +0,053, recall@5 +0,040, p95 53,6 s | **TOO SLOW**: tăng đủ ngưỡng nhưng chậm gấp hơn 20 lần mức cho phép (2,5 s) |

Diễn giải:

- **Hybrid là bước nhảy lớn nhất.** BM25 thêm vào dense nâng MRR từ 0,753 lên 0,840 và recall@5 từ 0,88 lên 0,92, gần như không tốn thời gian (p95 0,11 s). Nhóm hưởng lợi nhiều nhất là `policy` (MRR 0,48 lên 0,70), nơi câu hỏi chứa con số và từ khóa chính xác.
- **Cohere** đưa hai câu mà hybrid trượt hẳn (`beverly-installments`, `beverly-loan`) vào top 5 (rank 5), nên recall tăng lên 1,0. Nhưng nó đẩy tụt một số câu đang đúng (`hai-au-deposit` từ rank 1 xuống 3, `beverly-3br-area` từ 2 xuống 5), nên MRR giảm nhẹ. Mỗi câu tốn thêm khoảng 0,7 giây. Chênh lệch này là hai ba câu trên 25, nằm trong nhiễu.
- **bge-reranker-v2-m3** cho chất lượng tốt nhất ở nhóm `policy` (MRR 0,883, đưa cả hai câu Beverly lên rank 1) nhưng lại trượt `beverly-3br-area` và giảm ở nhóm `price` (0,800). Điểm tăng tổng thể (+0,053) chỉ vừa chạm ngưỡng.
- **Vì sao local chậm**: mỗi câu rerank 20 đoạn, mỗi đoạn tới 3200 ký tự (khoảng 1000 token), tức khoảng 20 nghìn token qua một model 568 triệu tham số trên CPU. Muốn dùng được cần GPU, hoặc giảm số ứng viên và độ dài đoạn đưa vào reranker. Cách giảm này chưa được đo nên chưa biết ảnh hưởng đến chất lượng.

### Hệ quả cho cấu hình

- Hybrid nên luôn bật: có lợi rõ, gần như không tốn độ trễ.
- Rerank bằng model local trên CPU không dùng được trong luồng chat.
- Cohere là lựa chọn duy nhất khả thi về độ trễ nhưng bằng chứng chưa rõ ràng: lợi ở recall, thiệt ở thứ hạng. Theo quy tắc ở trên thì không đạt.

### Quyết định

- **Giữ rerank Cohere** (`RERANK_ENABLED=true`, `RERANK_PROVIDER=cohere` trong `render.yaml`). Đây là quyết định có chủ đích, trái với phán quyết DROP của quy tắc: đưa đúng đoạn vào ngữ cảnh (recall@5 từ 0,92 lên 1,00) được ưu tiên hơn thứ hạng của đoạn đó, với cái giá khoảng 0,7 giây mỗi câu, nằm trong ngân sách. Nên đo lại khi có thêm tài liệu thật, vì chênh lệch MRR hiện chỉ là hai ba câu.
- **Tắt reranker local.** Container `reranker` không chạy và không nằm trong luồng chat, `RERANK_PROVIDER` mặc định là `cohere`. Mã provider `local` được giữ lại để dùng khi có GPU hoặc khi đã giảm số ứng viên và độ dài đoạn, nhưng phải được đo lại bằng `scripts/eval_retrieval.py` trước khi bật.

## Hạn chế

- Mẫu nhỏ (25 câu, 136 đoạn): chênh lệch một hai câu nằm trong nhiễu. Dùng bảng này như bài kiểm tra hồi quy, không phải benchmark.
- Câu hỏi và đáp án đều do người viết dựa trên tài liệu mẫu. Tài liệu mẫu ngắn và cùng khuôn mẫu, nên số liệu không đại diện cho tài liệu thật dài và lộn xộn hơn.
- Độ trễ đo trên một máy, không có tải đồng thời.
- Chỉ đo bước tìm đoạn. Câu trả lời cuối còn phụ thuộc vào LLM và bước kiểm chứng, được đo ở các lớp khác (bảng đầu tài liệu).
