# TODOS — Nâng cấp Auremont AI Agent

Cập nhật: 2026-12-09

Danh sách việc cần làm, xếp theo ưu tiên. Luồng mục tiêu và lý do của từng việc nằm trong [USER_FLOWS.md](USER_FLOWS.md); ở đây chỉ giữ việc, file chính và tiêu chí xong.

Khối lượng: **S** vài giờ đến một ngày, **M** vài ngày, **L** một tuần trở lên. Đây là ước lượng thô, chưa tính review và test.

## Nguyên tắc chung

Mọi việc trong file này, kể cả phần mở rộng, phải qua ba câu hỏi trước khi bắt đầu.

1. **Có đánh vào trọng tâm không?** Rủi ro chính của đề bài là dữ liệu chính thức bị cũ hoặc mâu thuẫn, AI bịa con số, và giá hay cam kết đến tay khách khi chưa có người xác nhận. Mỗi việc phải chỉ ra được nó giảm rủi ro nào, hoặc hoàn thiện bước nào trong [USER_FLOWS.md](USER_FLOWS.md). Không chỉ ra được thì không làm.
2. **Đây đã là cách nhỏ nhất chạy được chưa?** Ưu tiên tận dụng thứ repo đã có (pipeline ingest, verifier, Admin API) và dịch vụ managed sẵn có của AWS. Chỉ thêm công cụ hoặc service mới khi có số liệu cho thấy cách hiện tại không đủ, ví dụ log ghi nhận nhiều trang trích ra rỗng thì mới thêm Playwright.
3. **Có đo được là xong không?** Mỗi việc có tiêu chí xong kiểm tra được bằng test hoặc eval. Không có tiêu chí thì chưa được bắt đầu.

**Phạm vi kênh khách:** lõi là trợ lý cho Sale. Kênh khách là cửa tiếp nhận: trả lời thông tin công khai, hỏi rõ nhu cầu, thu lead, chuyển Sale. Khách không trả phí. Việc nào biến AI thành người tư vấn trọn gói thay Sale trên kênh khách thì không làm. Lý do và bảng ranh giới AI/Sale nằm ở mục "Phạm vi" trong [USER_FLOWS.md](USER_FLOWS.md).

Hạ tầng AWS ghi ở mục Hạ tầng. Phần mở rộng (data pipeline, model serving) theo thêm bốn ràng buộc riêng, ghi ở mục cuối.

## P0 — Sửa chỗ đang chạy sai yêu cầu

Các việc nhỏ, làm trước mọi nâng cấp khác: bốn lỗi ở kênh khách và câu trả lời, và bốn việc về retrieval (hybrid search và rerank đang tắt trên production).

- [x] **Cổng giá và điều kiện chuyển Sale trên kênh khách** (S-M).
  - Hai nhánh của `if result.requires_hitl` trong [customer_chat.py](../backend/routers/customer_chat.py) giống hệt nhau, nên giá và cam kết đi thẳng tới khách. Docstring của hàm đã mô tả đúng hành vi mong muốn, chỉ có code là sai.
  - `needs_human_handoff` trong [intent.py](../backend/ai/intent.py) chỉ chuyển Sale khi khách đòi gặp người hoặc đang bực bội. Câu hỏi giá chi tiết, đặt lịch đang được coi là tự phục vụ.
  - Xong khi:
    - Khách chỉ thấy khoảng giá tham khảo kèm ngày tài liệu.
    - Giá từng căn, chiết khấu, giữ căn, đặt cọc, đặt lịch, phương án vay: khách đã đăng ký thì vào hàng đợi Live Inbox, khách vãng lai thì được mời đăng ký.
    - Có test cho từng điều kiện và cho cả hai loại khách.
- [x] **Trang đăng nhập dùng được cho khách** (S). [Login.tsx](../frontend/src/routes/sale/Login.tsx) ghi "Dùng tài khoản nội bộ Sale hoặc Admin", placeholder là `admin`, nên khách quay lại không biết đăng nhập ở đâu. Popup trong chat ([RegisterGateModal.tsx](../frontend/src/components/RegisterGateModal.tsx)) đã đúng, giữ nguyên.
  - Xong khi: trang dùng chữ chung cho mọi người dùng, có link "Chưa có tài khoản? Đăng ký" sang `/register`, và khách đăng nhập xong vào được chat có lịch sử.
- [x] **Ảnh khớp chặt** (S). Khi không khớp, [answer_images_service.py](../backend/services/chat/answer_images_service.py) trả cả thư viện ảnh.
  - Xong khi: chỉ trả ảnh đúng dự án, tòa, loại căn, loại ảnh. Không có ảnh đúng thì nói rõ và đề xuất ảnh gần nhất. Mỗi ảnh có chú thích.
- [x] **Câu báo thiếu dữ liệu theo mẫu mức C** (S). Thay câu cố định "Không đủ thông tin, liên hệ Admin." trong [agent_pipeline.py](../backend/services/chat/agent_pipeline.py).
  - Xong khi: câu trả lời gồm phần đã có nguồn, phần còn thiếu và 2-3 lựa chọn tiếp theo. Với Sale thì nêu đích danh tài liệu còn thiếu.

**Retrieval: hybrid search và rerank.** Trong [config.py](../backend/core/config.py), `hybrid_search_enabled` và `rerank_enabled` mặc định là `False`, và [render.yaml](../render.yaml) không khai báo hai biến này. Vì vậy production đang chạy tìm kiếm dense thuần, cộng heuristic ưu tiên mã căn, trong khi README mô tả hệ thống là hybrid + rerank.

- [x] **Sửa lỗi bỏ qua rerank trong im lặng** (S). Ở [rag_service.py](../backend/services/chat/rag_service.py), hàm `_rerank` khi có `RERANK_ENABLED=true` nhưng thiếu `COHERE_API_KEY` thì rơi vào nhánh heuristic với `degraded=False`, nên trace trông như bình thường.
  - Xong khi: thiếu key thì có cảnh báo lúc khởi động, trace ghi `degraded=True`, và có test cho trường hợp này.
- [x] **Khai báo rõ cờ retrieval trong cấu hình deploy** (S). Ghi `HYBRID_SEARCH_ENABLED` và `RERANK_ENABLED` trong [render.yaml](../render.yaml), sau này trong cấu hình AWS, không dựa vào giá trị mặc định.
  - Xong khi: trace của production ghi `ranker=cohere` (sau này là Bedrock) và có bước fusion RRF.
  - Ghi chú: cờ đã khai báo trong `render.yaml` (kèm `RERANK_PROVIDER=cohere`); việc kiểm tra trace trên production còn chờ lần deploy tới.
- [x] **Đo retrieval bằng golden dataset** (S-M). Mỗi câu trong [golden_dataset.py](../eval/golden_dataset.py) ghi tài liệu hoặc chunk đúng. So recall@5 và MRR giữa ba cấu hình: chỉ dense, hybrid, và hybrid + rerank. Bộ tài liệu mẫu trong [seed-data/documents/](../seed-data/documents/) có cấu trúc giống nhau giữa các dự án, nên là ca kiểm tra tốt.
  - Xong khi: có bảng kết quả trong [eval/results/](../eval/results/). Giữ rerank nếu chỉ số tăng rõ và p95 vẫn trong `chat_latency_budget_seconds = 5.0`; nếu không thì ghi lại lý do tắt.
  - Kết quả: [eval/results/retrieval_eval.md](../eval/results/retrieval_eval.md), mô tả trong [EVAL.md](EVAL.md). Giữ Cohere có chủ đích (recall@5 0,92 lên 1,00, MRR không tăng); tắt reranker local (p95 53 s trên CPU).
- [x] **Bỏ qua rerank khi số ứng viên không vượt `top_k`** (S). Lúc đó không còn gì để lọc, gọi thêm chỉ tốn độ trễ. Trường hợp này hay gặp khi lọc theo một dự án có ít tài liệu.
  - Xong khi: có test cho thấy không gọi Cohere khi số ứng viên ≤ `top_k`, và trace ghi lý do bỏ qua.

## P1 — Khắc phục điểm yếu

- [ ] **Kiểm tra từng con số bằng code** (M). Mọi giá, phần trăm, ngày trong câu trả lời phải có trong context hoặc kết quả tool. File: [guardrails.py](../backend/ai/guardrails.py), [verifier_service.py](../backend/services/chat/verifier_service.py).
- [ ] **Chặn chính sách hết hiệu lực** (S-M). Dùng cột `effective_date` có sẵn để không nêu chính sách quá hạn như đang áp dụng (ví dụ seed Hải Âu: lãi suất 0% đến 30/08/2020).
- [ ] **Retrieve lại khi thiếu bằng chứng** (S). Verifier báo `missing-evidence` thì retrieve lại 1 lần với truy vấn mở rộng rồi sinh lại câu trả lời; lỗi do viết sai thì giữ cách viết lại như hiện nay. File: [agent_pipeline.py](../backend/services/chat/agent_pipeline.py).
- [ ] **Risk check bớt bắt nhầm** (S). Không bật HITL cho số mô tả như diện tích hay số tầng (eval TC4). File: [guardrails.py](../backend/ai/guardrails.py).
- [ ] **Giới hạn hỏi gợi mở** (S). Mỗi lượt hỏi đúng 1 câu và không hỏi lại điều memory đã biết. Sau 2 lượt vẫn mơ hồ thì trả lời theo giả định và nêu rõ giả định. File: [prompts.py](../backend/ai/prompts.py).
- [ ] **Guardrail còn thiếu** (S mỗi việc):
  - [ ] Dự án ngoài danh mục: nói rõ chưa có dữ liệu, gợi ý dự án tương tự.
  - [ ] Chặn từ khóa nội bộ (hoa hồng, chiết khấu nội bộ) trên kênh khách và trong nháp co-pilot.
  - [ ] So sánh với dự án ngoài danh mục: chỉ dùng dữ kiện, không nhận xét tiêu cực.

## P1 — Tính năng mới

- [ ] **So sánh nhiều căn hoặc nhiều phân khu** (M). Tách câu hỏi, retrieve song song, rồi để code dựng bảng và tính đơn giá/m², chênh lệch. Tiêu chí nào thiếu thì ghi "chưa có dữ liệu". File: [agent_pipeline.py](../backend/services/chat/agent_pipeline.py), [rag_service.py](../backend/services/chat/rag_service.py).
- [ ] **Bộ tính tiền từng đợt và khoản vay** (M). Service mới trong [backend/services/chat/](../backend/services/chat/). LLM không tự tính; câu trả lời hiện công thức và giả định (lãi suất, kỳ hạn, tỷ lệ vay).
- [ ] **Chuyển Sale khi thiếu dữ liệu** (S-M). Sau một lần trả lời theo mức C, nếu khách đã đăng ký vẫn hỏi tiếp đúng phần thiếu thì AI đề nghị nối Sale. Khách đồng ý thì vào hàng đợi Live Inbox, kèm ghi chú phần thông tin còn thiếu cho Sale. Làm sau việc "Câu báo thiếu dữ liệu theo mẫu mức C" ở P0. File: [customer_chat.py](../backend/routers/customer_chat.py), [agent_pipeline.py](../backend/services/chat/agent_pipeline.py).
  - Xong khi: có test cho chuỗi mức C rồi hỏi tiếp rồi đề nghị nối Sale, và khách vãng lai đi cùng chuỗi đó thì được mời đăng ký.
- [ ] **Hàng đợi lỗ hổng kiến thức** (S-M). Ghi câu hỏi bị `missing-evidence` lên admin dashboard để Admin bổ sung tài liệu. File: [verifier_service.py](../backend/services/chat/verifier_service.py), [admin_observability.py](../backend/routers/admin_observability.py).
- [ ] **Từ chối thẻ HITL kèm lý do** (S). Thêm endpoint từ chối cạnh `POST /hitl/{id}/confirm` và ghi audit; Admin xem lý do trong dashboard. File: [hitl.py](../backend/routers/hitl.py), [HitlCard.tsx](../frontend/src/routes/sale/HitlCard.tsx).
- [ ] **Đánh dấu nháp co-pilot** (S). Trong nháp, đánh dấu nội dung chỉ dành cho nội bộ và con số cần xác nhận trước khi Sale gửi khách. File: [sale_live.py](../backend/routers/sale_live.py).

## P2 — Tính năng mở rộng

- [ ] **Bảng metadata ảnh** (M-L). Model và migration mới, gắn nhãn tự động, Admin duyệt; [answer_images_service.py](../backend/services/chat/answer_images_service.py) chuyển sang tra bảng này.
- [ ] **Tiện ích xung quanh** (M, sau đó L). Làm bảng POI theo dự án trước, sau đó mới thêm tool Maps API. Câu trả lời ghi nguồn và thời điểm, không dùng web mở, không hứa thời gian di chuyển giờ cao điểm.
- [ ] **Soạn tin gửi khách và xử lý phản đối** trong phiên chat AI của Sale (M). Viết theo hồ sơ khách. Tin có giá vẫn phải qua HITL. File: [prompts.py](../backend/ai/prompts.py), [intent.py](../backend/ai/intent.py).

## Xuyên suốt — Đánh giá

- [ ] **Golden dataset theo nhóm câu hỏi** (M). Mỗi câu có `source`, `must_include`, `must_not_claim`. Phủ các nhóm: so sánh, câu hỏi nhiều ý, tính toán, ảnh, thiếu dữ liệu, ngoài danh mục, cổng giá kênh khách. File: [golden_dataset.py](../eval/golden_dataset.py).
- [ ] Chạy eval trước và sau mỗi việc P0/P1 và ghi kết quả vào [CHANGELOG.md](../CHANGELOG.md).

## Hạ tầng — AWS, Bedrock và Langfuse

Bedrock là dịch vụ gọi model, không phải nơi chạy app. Vì vậy kế hoạch gồm hai phần: đổi nhà cung cấp model sang Bedrock, và đưa app lên hạ tầng AWS. Dùng Claude qua Bedrock còn khớp với tech stack đề bài yêu cầu (Claude hoặc GPT-4o). Phần này làm sau P0, song song với P1.

### Kiến trúc đích

| Thành phần | Hiện tại | Trên AWS | Ghi chú |
| --- | --- | --- | --- |
| LLM | Gemini qua [gemini_client.py](../backend/core/gemini_client.py) | Bedrock, Converse API | Dùng IAM role, không dùng API key |
| Embedding | `gemini-embedding-001` | Cohere Embed Multilingual v3 hoặc Titan Text Embeddings V2 trên Bedrock | Chọn bằng eval retrieval; đổi embedding thì phải index lại |
| Rerank | Cohere API | Cohere Rerank 3.5 qua Bedrock Rerank API (nên làm) | Cùng model, nhưng chunk của tài liệu nội bộ (bảng giá, CSBH) nằm lại trong AWS thay vì gửi sang API của Cohere; gộp hóa đơn và dùng IAM. Làm cùng H1. |
| Backend, Qdrant, Redis | Render, docker-compose | Một máy EC2 chạy docker compose | Qdrant sao lưu bằng EBS snapshot; Redis chỉ chuyển sang ElastiCache khi cần chạy nhiều máy |
| MySQL | Container | RDS MySQL | Dữ liệu nghiệp vụ, cần backup tự động |
| File và ảnh | MinIO | S3 | Thư viện `minio` nói chuyện được với S3 |
| Frontend | Render hoặc dev server | S3 + CloudFront | Bản build Vite là file tĩnh |
| Secrets | Biến môi trường | SSM Parameter Store hoặc Secrets Manager | |
| Trace LLM | JSONL và bảng MySQL qua [tracing.py](../backend/core/tracing.py) | Langfuse Cloud | Xem H4 |

### Việc cần làm

- [ ] **H1. Tách lớp gọi LLM, thêm provider Bedrock** (M).
  - Hiện mọi lời gọi đi qua `generate_text`, `generate_json`, `client_models_generate` trong [gemini_client.py](../backend/core/gemini_client.py), với ba vai trò `gemini_model_fast`, `gemini_model_accurate`, `gemini_model_background` trong [config.py](../backend/core/config.py).
  - Tách thành một lớp chung, giữ nguyên chữ ký hàm. Mỗi vai trò chọn provider và model qua setting.
  - Provider Bedrock dùng Converse API qua `boto3`. Với `generate_json`, kiểm tra cách model đã chọn hỗ trợ đầu ra theo schema trên Bedrock (tool use hoặc JSON schema).
  - Trong lúc chuyển, Bedrock lỗi thì quay về Gemini. Chuyển xong thì gỡ Gemini để bớt một nhà cung cấp.
  - Chuyển rerank trong [cohere_client.py](../backend/core/cohere_client.py) sang Bedrock Rerank API (`cohere.rerank-v3-5:0`), giữ nguyên cơ chế quay về heuristic khi lỗi.
  - Xong khi: golden dataset chạy với Bedrock không thấp hơn Gemini, và p95 nằm trong `chat_latency_budget_seconds = 5.0`.
- [ ] **H2. Chọn model và region** (S).
  - Mặc định: Claude Haiku cho vai trò `fast` và `background`, Claude Sonnet cho `accurate`, lấy phiên bản mới nhất có trên Bedrock.
  - Ứng viên rẻ hơn: Qwen3 dạng managed trên Bedrock (có từ 9/2025). Bản managed lúc ra mắt là 32B trở lên, không có 8B hay 14B, nên model 8B-16B vẫn phải self-host (giai đoạn 3 bên dưới).
  - Region: ưu tiên region gần Việt Nam như Singapore. Kiểm tra trên console xem model có ở region đó không, hoặc phải dùng cross-region inference. Đo độ trễ thực tế.
- [ ] **H3. Đổi embedding và index lại an toàn** (M).
  - Viết script index sang collection mới, kiểm tra số điểm, chạy eval phần retrieval. Đạt thì đổi alias của Qdrant; lỗi thì alias giữ nguyên.
  - Cho `qdrant_collection` trỏ tới alias. Cần kiểm tra code tạo collection trong [vector_store_service.py](../backend/services/documents/vector_store_service.py).
  - Script này dùng lại ở giai đoạn 3: DAG `reindex` chỉ bọc nó, không viết lại.
  - Xong khi: chỉ số retrieval trên golden dataset không thấp hơn hiện tại, và chat không gián đoạn khi đổi alias.
- [ ] **H4. Langfuse** (M).
  - **Dùng Langfuse Cloud.** Bản self-host v3 cần Postgres, ClickHouse, Redis, S3 cộng hai container web và worker; riêng ClickHouse đã cần khoảng 8 GiB RAM. Quá nặng so với project, nên chỉ self-host khi chính sách dữ liệu bắt buộc.
  - Mỗi câu hỏi là một trace, mỗi node LangGraph là một span. Ghi model, token, chi phí và độ trễ.
  - **Che dữ liệu trước khi gửi ra ngoài:**
    - PII của khách che bằng [pii.py](../backend/utils/pii.py), gắn vào hàm mask của SDK.
    - Với tài liệu INTERNAL, chỉ gửi id và tiêu đề tài liệu, không gửi toàn văn chunk.
  - Đẩy điểm verifier và kết quả thẻ HITL (xác nhận hoặc từ chối) thành score trên trace tương ứng.
  - Đồng bộ một chiều golden dataset từ [golden_dataset.py](../eval/golden_dataset.py) sang Langfuse Dataset. Repo vẫn là nguồn gốc duy nhất.
  - Thay sink JSONL trong [tracing.py](../backend/core/tracing.py) bằng Langfuse.
  - Giữ `audit_logs` và `hitl_logs` trong MySQL: đó là hồ sơ nghiệp vụ, không phải observability.
  - Bảng `pipeline_trace_runs`, `llm_usage_events` và dashboard [admin_observability.py](../backend/routers/admin_observability.py): chạy song song với Langfuse khoảng 2 tuần rồi mới quyết định giữ hay bỏ, tránh hai nơi cùng đếm một thứ.
- [ ] **H5. Đưa app lên AWS** (M).
  - EC2 chạy docker compose (backend, Qdrant, Redis), RDS MySQL, S3 cho file và ảnh, S3 + CloudFront cho frontend.
  - Đổi [minio_client.py](../backend/core/minio_client.py) sang endpoint S3 và IAM role. Cần kiểm tra lại link public và presigned của bucket ảnh.
  - IAM role của EC2 chỉ có quyền `bedrock:InvokeModel` cho đúng các model ID đã chọn.
  - Giữ [render.yaml](../render.yaml) đến khi AWS chạy ổn rồi mới gỡ.
  - Xong khi: mọi luồng trong [USER_FLOWS.md](USER_FLOWS.md) chạy trên AWS, và không còn API key LLM nào trong biến môi trường.

## Mở rộng — Data pipeline và model serving

Mục tiêu: trưng kỹ năng data engineering và model serving bằng những bài toán có thật trong đề, không dựng pipeline cho có.

Bài toán gốc **không đòi hỏi** data engineering phức tạp: khoảng 17 dự án, vài chục tài liệu do Admin upload, và tồn kho đọc trực tiếp từ inventory API. Vì vậy phần này nhỏ, tùy chọn, tách khỏi app, và chỉ bắt đầu sau khi P0 và phần hạ tầng xong.

### Bốn ràng buộc giữ scope gọn

1. **App chạy được khi không có phần mở rộng.**
   - Airflow và vLLM nằm trong profile riêng của [docker-compose.yml](../docker-compose.yml) (`pipeline`, `gpu`), không bật mặc định.
   - Hạ tầng AWS chính (H5) không phụ thuộc vào chúng. Tắt phần mở rộng thì app vẫn đủ tính năng.
2. **Pipeline không ghi tắt vào hệ thống của app.**
   - Pipeline chỉ đọc MySQL.
   - Khi cần ghi ngược thì đi qua Admin API, giống cách [ingest_sample_documents.py](../scripts/ingest_sample_documents.py) đang làm, để mọi cổng kiểm tra của app vẫn có hiệu lực.
   - Không ghi thẳng vào Qdrant hay bảng của app.
3. **Tối đa 4 DAG.** Mỗi DAG chạy theo ngày logic, chạy lại không sai (idempotent), và backfill được. Cần DAG thứ năm thì phải ghi lý do vào file này trước.
4. **Tận dụng thứ đã có, chỉ thêm ba thành phần:**
   - Airflow (LocalExecutor) và một Postgres nhỏ làm metadata, chạy trên máy EC2 sẵn có hoặc một máy EC2 nhỏ riêng. Không dùng MWAA.
   - vLLM trên một máy EC2 GPU, chỉ bật khi benchmark.
   - Langfuse Cloud không thêm container nào.
   - Lake là S3 (Parquet), có sẵn từ H5.
   - Warehouse là DuckDB và dbt-duckdb. Cả hai là thư viện và file, đọc thẳng từ S3, không thêm server.
   - Che PII bằng [pii.py](../backend/utils/pii.py) có sẵn.

### Bốn bài toán, mỗi bài gắn với một rủi ro của đề

| Bài toán | Rủi ro được giảm | Kỹ năng trưng ra |
| --- | --- | --- |
| **A. Lịch sử giá và tồn kho** | Giá đổi theo đợt mở bán nhưng không có lịch sử, nên không biết bảng giá đã index còn khớp với API hay không | Snapshot hằng ngày, lưu lịch sử thay đổi (SCD type 2), data contract, phát hiện thay đổi |
| **B. Vòng phản hồi chất lượng** | Không biết AI sai ở đâu, ở dự án nào. Langfuse lo từng câu trả lời (trace, điểm, độ trễ, chi phí); lake lo mức nghiệp vụ (dự án, Sale, phễu lead) | Load tăng dần, che PII trước khi đưa vào lake, mô hình hóa bằng dbt, data test |
| **C. Index lại Qdrant an toàn** | Đổi embedding model bắt buộc index lại toàn bộ; làm sai thì chat chết giữa chừng | Backfill, chạy lại không sai, đổi collection kiểu blue/green qua alias |
| **D. Kiểm định model trước khi dùng** | Model self-host kém hơn mà vẫn được đưa vào dùng thì AI bịa nhiều hơn | Model serving, eval tự động làm cổng, so với mốc Bedrock |

B và D tạo thành một vòng khép kín: dữ liệu vận hành bổ sung golden dataset, eval quyết định model nào được dùng, model mới lại sinh thêm dữ liệu.

### Giai đoạn 0 — Điều kiện tiên quyết

- [ ] P0 ở trên đã xong. Lõi còn chạy sai thì pipeline không có giá trị.
- [ ] H1-H5 đã xong: app chạy trên AWS, trace đã vào Langfuse.
- [ ] Golden dataset phủ đủ các nhóm câu hỏi (mục Xuyên suốt), chạy được bằng một lệnh qua [run_eval.py](../scripts/run_eval.py).

### Giai đoạn 1 — Lake và phân tích nghiệp vụ (M)

Độ trễ, chi phí, phân bố FailureMode của verifier đã có trên Langfuse, nên lake **không** làm lại các chỉ số đó.

- [ ] Airflow chạy trong profile `pipeline`, Postgres riêng làm metadata.
- [ ] DAG `ops_to_lake`:
  - Đọc tăng dần các bảng `messages`, `chat_sessions`, `hitl_logs`, `feedback`, `leads`.
  - Che PII.
  - Ghi Parquet vào S3, chia thư mục theo ngày.
- [ ] dbt-duckdb, đi từ staging lên mart:
  - Tỉ lệ thẻ HITL bị từ chối theo dự án và theo lý do (cần việc "Từ chối thẻ HITL kèm lý do" ở P1).
  - Lỗ hổng kiến thức hay gặp theo dự án.
  - Phễu lead: khách ẩn danh, đăng ký, chuyển Sale, Sale nhận.
- [ ] dbt test: `not_null`, `unique`, `accepted_values` cho trạng thái phiên và lý do từ chối HITL.
- [ ] Admin dashboard hiển thị mart (xuất file hoặc một endpoint chỉ đọc).
- Xong khi:
  - Chạy lại cùng một ngày cho kết quả y hệt.
  - Có test chứng minh lake không chứa PII.
  - Backfill 30 ngày chạy được.

### Giai đoạn 2 — Lịch sử giá và tồn kho (M-L)

- [ ] DAG `inventory_snapshot` chạy hằng ngày:
  - Đọc inventory API.
  - Kiểm tra data contract bằng model Pydantic.
  - Bản ghi sai contract vào bảng cách ly, không làm hỏng cả lô.
- [ ] Lưu lịch sử giá và trạng thái căn theo SCD type 2 (`valid_from`, `valid_to`) trong lake.
- [ ] Phát hiện lệch giá giữa snapshot và tài liệu `price_list` đã index:
  - Cần trích bảng giá sang dạng có cấu trúc lúc ingest.
  - Cần một endpoint tạo conflict flag cho service account. Hiện [admin_conflicts.py](../backend/routers/admin_conflicts.py) chỉ có resolve và dismiss.
- [ ] Giữ nguyên quyết định trong [inventory_service.py](../backend/services/chat/inventory_service.py): tồn kho không đưa vào Qdrant. Lịch sử chỉ nằm trong lake.
- Xong khi:
  - Đổi giá trên mock API thì lần chạy sau có cờ mâu thuẫn trong dashboard.
  - Dữ liệu sai contract không làm DAG thất bại.

### Giai đoạn 3 — Self-host bằng vLLM, so với mốc Bedrock (M-L)

Bedrock là đường chính trên production. Phần self-host chủ yếu để trưng kỹ năng serving và để có số liệu so sánh chi phí, chất lượng. Với lượng truy cập thấp, gọi Bedrock theo request rẻ hơn giữ một GPU chạy cả ngày. Vì vậy self-host chỉ thay Bedrock cho một vai trò khi số liệu cho thấy có lợi.

**3.1. Thêm provider tương thích OpenAI API (S).** vLLM dùng API này. Provider cắm vào lớp chung đã tách ở H1, đặt qua setting như `LLM_PROVIDER_BACKGROUND=vllm`, `VLLM_BASE_URL`, `VLLM_MODEL`. Lỗi thì quay về Bedrock.

**3.2. Chọn model 8B-16B (S-M).** Chạy golden dataset với từng ứng viên, đo faithfulness, trích nguồn đúng, văn phong tiếng Việt, tỉ lệ JSON hợp lệ và độ trễ. Trước khi bắt đầu, kiểm tra lại phiên bản mới nhất của từng dòng model.

| Ứng viên | Ghi chú |
| --- | --- |
| Qwen3-8B, Qwen3-14B | Đa ngữ, hỗ trợ tiếng Việt; tắt chế độ thinking (`enable_thinking: false`) để giữ độ trễ |
| Qwen2.5-14B-Instruct | Thế hệ trước, đã nhiều người kiểm chứng, có sẵn bản AWQ |
| Gemma 3 12B | Đa ngữ, cần kiểm tra giấy phép sử dụng |
| Llama 3.1 8B Instruct | Mốc so sánh phổ biến |
| VinaLlama-7B-chat | Fine-tune riêng cho tiếng Việt nhưng chỉ 7B và dựa trên Llama 2; chỉ dùng làm mốc so sánh văn phong |

**3.3. Serve bằng vLLM trên EC2 GPU (M).**

- [ ] Một máy EC2 có GPU 24 GB (ví dụ dòng g6 với GPU L4), chạy `vllm serve <model>` trong profile `gpu`. Chỉ bật khi benchmark hoặc khi một vai trò đã chuyển sang self-host.
- [ ] Lượng tử hóa AWQ/GPTQ 4-bit hoặc FP8 cho model 14B để vừa GPU 24 GB.
- [ ] Bật prefix caching (`--enable-prefix-caching`): system prompt dài và lặp lại giữa các request.
- [ ] Giới hạn `--max-model-len` (khoảng 8-16K) và chỉnh `--gpu-memory-utilization` để dành bộ nhớ cho KV cache.
- [ ] Dùng structured output (JSON schema qua `response_format`) cho verifier, phân loại tài liệu, chấm điểm lead.
- [ ] Đo p50/p95 độ trễ, throughput khi nhiều request đồng thời, và chi phí trên 1.000 câu hỏi so với Bedrock.

Về bộ nhớ: model 8B ở FP16 cần khoảng 16 GB chỉ cho trọng số; model 14B ở 4-bit cần khoảng 9-10 GB. Cả hai vừa GPU 24 GB, nhưng phải đo lại với độ dài ngữ cảnh thực tế.

**3.4. DAG `eval_gate`.**

- [ ] Chạy golden dataset với model ứng viên dưới dạng experiment trên Langfuse Dataset, so với mốc Bedrock theo ngưỡng đã chốt.
- [ ] DAG chỉ báo đạt hay không đạt. Việc đổi config vẫn do người quyết định.

**3.5. DAG `reindex`.**

- [ ] Bọc script index lại của H3, chạy khi có người trigger: đổi embedding model hoặc đổi cách chunk. Airflow lo retry, log và lịch sử chạy.

**3.6. Thứ tự chuyển vai trò sang self-host (chỉ khi `eval_gate` đạt và chi phí có lợi):**

1. Tác vụ nền: phân loại tài liệu, quét mâu thuẫn, chấm điểm lead, tóm tắt khách.
2. Các lời gọi nhanh trên đường chat.
3. Sinh câu trả lời và verifier.

Phương án khác: nếu sau này có model tự fine-tune và muốn serving được quản lý sẵn, có thể dùng Bedrock Custom Model Import. Nó hỗ trợ các kiến trúc Qwen2 và Qwen2.5 nhưng không nhận model đã lượng tử hóa. Kiểm tra lại danh sách kiến trúc hiện tại trước khi dùng.

### Giai đoạn 4 — Tùy chọn: Nhập tài liệu từ URL (L)

Chỉ làm khi giai đoạn 1-2 xong và có nhu cầu thật, ví dụ tiện ích xung quanh hay tin khu vực (gắn với P2 "Tiện ích xung quanh"). Crawl không đánh vào rủi ro chính, còn mang thêm dữ liệu nhiễu, nên luôn để cuối.

- [ ] Admin dán URL trong app, backend tải và trích nội dung. Đây không phải một DAG mới.
  - Bản đầu: Admin tự bấm để tải lại trang.
  - Chỉ lên lịch tự động khi Admin thực sự dùng thường xuyên.
- [ ] Công nghệ:
  - `httpx` tải trang, có kiểm tra robots.txt.
  - `trafilatura` trích nội dung chính.
  - `extruct` đọc JSON-LD hoặc schema.org.
  - PyMuPDF đọc PDF đính kèm.
  - Playwright chỉ thêm khi log cho thấy nhiều trang trích ra rỗng.
- [ ] Các cổng chất lượng, theo thứ tự:
  1. Allowlist domain theo mức tin cậy.
  2. Trích nội dung chính.
  3. Bỏ bài trùng hoặc gần trùng.
  4. Quét prompt injection.
  5. Phân loại và khớp dự án trong catalog; dưới ngưỡng thì loại.
  6. Quét mâu thuẫn, trong đó tài liệu chính thức luôn thắng.
  7. Vào hàng chờ Admin duyệt.
  8. Gắn `fetched_at` và `expires_at`.
- [ ] Chunk lấy từ web:
  - Mang `source_type=web` và xếp hạng thấp hơn tài liệu chính thức.
  - **Không bao giờ làm nguồn cho giá, chiết khấu hay cam kết.**

### Cố ý không làm

Dưới đây là những thứ không làm, kèm lý do, để trả lời khi có người hỏi "sao không dùng X":

| Không làm | Lý do |
| --- | --- |
| Thu phí khách hàng, hoặc khóa thông tin sau tường đăng ký | Doanh thu là B2B theo ghế Sale; kênh khách miễn phí để thu lead. Tài liệu luôn có lỗ hổng, nên khách trả phí sẽ thất vọng nhanh hơn. Đăng ký chỉ mang lại memory, nhiều lượt hơn và đường đến Sale thật |
| Kafka, streaming, CDC (Debezium) | Vài nghìn dòng mỗi ngày, batch theo ngày là đủ; tồn kho cần thời gian thực thì đã có API trực tiếp |
| Spark, Athena, Redshift | DuckDB đọc thẳng Parquet trên S3 là đủ cho khối lượng này |
| Feature store | Chưa có model nào cần feature trực tuyến |
| Kubernetes, EKS, ECS | Docker Compose trên EC2 là đủ cho một máy app và một máy GPU bật khi cần |
| MWAA (Airflow managed của AWS) | Tốn vài trăm USD mỗi tháng kể cả khi không chạy DAG nào; Airflow trong compose là đủ cho tối đa 4 DAG |
| Langfuse self-host | Cần thêm Postgres, ClickHouse, Redis, S3 và hai container; chỉ làm khi chính sách dữ liệu bắt buộc |
| Langfuse prompt management | Prompt nằm trong git ([prompts.py](../backend/ai/prompts.py)) thì review và test được cùng code, và app không phụ thuộc Langfuse lúc chạy |
| Bedrock Knowledge Bases, Bedrock Agents | Sẽ thay pipeline RAG và LangGraph đang có, làm mất lọc quyền INTERNAL/PUBLIC, cách ly tài liệu mâu thuẫn, hybrid search và verifier |
| Bedrock Guardrails thay guardrails hiện có | Guardrails trong code đã có test và hiểu tiếng Việt theo ngữ cảnh BĐS; chỉ cân nhắc thêm làm một lớp phụ |
| SageMaker endpoint cho model self-host | vLLM trên EC2 cho thấy rõ kỹ năng serving; muốn serving được quản lý sẵn thì dùng Bedrock Custom Model Import |
| Crawl diện rộng tự động, không qua duyệt | Đi ngược mục tiêu chống bịa và cổng duyệt tài liệu của repo |
| Fine-tune (LoRA) | Chỉ cân nhắc khi lake đã có vài nghìn câu trả lời được Sale xác nhận hoặc sửa; trước đó chưa đủ dữ liệu |
