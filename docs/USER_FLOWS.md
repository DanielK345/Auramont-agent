# Auremont AI Agent — User flow Khách hàng & Sale

Cập nhật: 2026-12-08

## Mục đích và cách đọc

Tài liệu mô tả luồng mục tiêu của Auremont cho hai đối tượng: khách hàng tự tra cứu trên web và Sale dùng AI tại điểm bán. Hai luồng dùng chung một pipeline trả lời, nhưng khác nhau ở quyền xem tài liệu, ai chịu trách nhiệm với con số, và cách chuyển giao giữa AI với người.

| Đối tượng | Kênh | Quyền tài liệu | Ai xác nhận giá/cam kết |
| --- | --- | --- | --- |
| Khách hàng (ẩn danh hoặc đã đăng ký) | Customer chat trên web | Chỉ tài liệu công khai | Sale, sau khi chuyển giao |
| Sale | Sale app (đăng nhập) | Nội bộ + công khai | Chính Sale, qua thẻ HITL |

Mỗi luồng có một sơ đồ tổng quan và một sơ đồ nhỏ cho từng bước, tất cả vẽ dọc, đọc từ trên xuống. Mỗi node thuộc một trong ba loại:

| Ký hiệu | Ý nghĩa |
| --- | --- |
| Viền thường, không nhãn | Đã có trong repo và chạy đúng luồng mục tiêu |
| Nhãn **MỚI**, viền nét đứt | Chưa có trong repo, phải làm mới |
| Nhãn **SỬA LỖI**, viền đậm | Code đã có nhưng đang chạy sai yêu cầu, cần sửa |

Khi một bước đã có một phần, sơ đồ tách thành hai node: phần đã có để viền thường, phần cần thêm mang nhãn MỚI. Danh sách việc cần làm nằm ở mục cuối.

## Luồng khách hàng

Khách luôn nhận được một bước tiếp theo: câu trả lời có nguồn, một câu hỏi gợi mở, hoặc chuyển cho Sale. Giá chính xác và cam kết không bao giờ đi thẳng từ AI tới khách. Mỗi câu hỏi của khách còn được chấm điểm lead (HOT/WARM) song song, không chặn luồng trả lời.

### Tổng quan

```mermaid
flowchart TD
    A(["Khách vào Landing hoặc trang dự án"]) --> B["Mở chat Aura, phiên ẩn danh"]
    B --> C["Khách gửi câu hỏi"]
    C --> S1["Bước 1: cổng vào"]
    S1 --> S2["Bước 2: hiểu câu hỏi"]
    S2 --> S3["Bước 3: trả lời và kiểm tra"]
    S3 --> S4["Bước 4: cổng giá và chuyển Sale"]
    S4 --> C
```

### Bước 1: Cổng vào

```mermaid
flowchart TD
    C["Khách gửi câu hỏi"] --> D{"Phiên đang do ai xử lý?"}
    D -- "Chờ Sale hoặc Sale đang xử lý" --> D1(["Lưu tin nhắn, AI im lặng, Sale trả lời"])
    D -- "AI" --> E{"Còn lượt hỏi?"}
    E -- "Ẩn danh đủ 3 lượt hoặc hết lượt trong ngày" --> E1(["Mời đăng ký hoặc đăng nhập"])
    E -- "Còn lượt" --> F{"Muốn gặp người hoặc đang bực bội?"}
    F -- "Có, khách ẩn danh" --> E1
    F -- "Có, đã đăng nhập" --> H(["Sang bước 4: chuyển Sale"])
    F -- "Không" --> G{"Preflight có vi phạm?"}
    G -- "Có" --> G1(["Từ chối ngắn kèm một hướng hợp lệ"])
    G -- "Không" --> NEXT(["Sang bước 2"])
```

Preflight chặn prompt injection, yêu cầu phạm pháp, thông tin cá nhân, phân biệt đối xử, dấu hiệu lừa đảo và tìm nhà thuê.

### Bước 2: Hiểu câu hỏi

```mermaid
flowchart TD
    I["Xác định dự án, phân khu, tòa; đọc nhu cầu từ memory"] --> J{"Câu hỏi đủ rõ?"}
    J -- "Thiếu mục đích, loại hình hoặc ngân sách" --> J1(["Hỏi gợi mở đúng 1 câu kèm quick replies"])
    J -- "Đủ" --> K{"Loại câu hỏi"}
    K -- "Thông tin, chính sách công khai" --> Q1["RAG tài liệu PUBLIC + catalog"]
    K -- "Tìm căn, còn căn không" --> Q2["Inventory API + tiêu chí của phiên"]
    K -- "So sánh 2 căn hoặc 2 phân khu" --> Q3["MỚI: tách câu hỏi, bảng so sánh do code tính"]
    K -- "Tiền từng đợt, khoản vay" --> Q4["MỚI: bộ tính toán có công thức"]
    K -- "Xung quanh, khoảng cách" --> Q5["MỚI: bảng POI hoặc Maps API"]
    K -- "Ảnh, mặt bằng" --> Q6["Chọn ảnh theo tên file và metadata"]
    Q6 --> Q7["MỚI: khớp chặt; không khớp thì nói rõ, không trả cả thư viện"]
    Q1 & Q2 & Q3 & Q4 & Q5 & Q7 --> NEXT(["Sang bước 3"])

    classDef new stroke-dasharray: 5 4,stroke-width:2px
    class Q3,Q4,Q5,Q7 new
```

### Bước 3: Trả lời và kiểm tra

```mermaid
flowchart TD
    L["Sinh câu trả lời có trích nguồn"] --> V["MỚI: code kiểm tra từng con số và hạn hiệu lực"]
    V --> M{"Verifier chấm faithfulness, relevancy, completeness"}
    M -- "Viết sai, còn ngân sách thời gian" --> R["Viết lại 1 lần"]
    R --> V
    M -- "Thiếu bằng chứng, chưa retrieve lại" --> RR["MỚI: retrieve lại 1 lần với truy vấn mở rộng"]
    RR --> L
    M -- "Vẫn thiếu bằng chứng" --> M1(["MỚI: trả phần có, nêu phần thiếu, đưa 2-3 lựa chọn tiếp theo"])
    M1 -.-> GAP["MỚI: ghi lỗ hổng kiến thức cho Admin"]
    M -- "Đạt" --> NEXT(["Sang bước 4"])

    classDef new stroke-dasharray: 5 4,stroke-width:2px
    class V,RR,M1,GAP new
```

### Bước 4: Cổng giá và chuyển Sale

```mermaid
flowchart TD
    N{"SỬA LỖI: có giá chính xác, chiết khấu hoặc cam kết?"} -- "Không" --> O(["Trả lời + nguồn + ảnh + câu hỏi gợi ý"])
    N -- "Có" --> N1["MỚI: chỉ đưa khoảng giá tham khảo, ghi ngày tài liệu"]
    N1 --> N2{"Khách cần giá chính xác, giữ căn hoặc đặt lịch?"}
    N2 -- "Không" --> O
    N2 -- "Có, khách ẩn danh" --> E1(["Mời đăng ký hoặc đăng nhập"])
    N2 -- "Có, đã đăng nhập" --> H1["Chuyển WAITING_SALE, vào hàng đợi Live Inbox"]
    H1 --> H2["Sale nhận khách: luồng Sale, bước 4"]
    H2 --> H3(["Sale kết thúc hoặc khách bấm quay lại AI: về chat với AI"])

    classDef new stroke-dasharray: 5 4,stroke-width:2px
    classDef fix stroke-width:4px
    class N1 new
    class N fix
```

Về cổng giá N: code đã có điểm rẽ `if result.requires_hitl` trong [customer_chat.py](../backend/routers/customer_chat.py), nhưng hai nhánh giống hệt nhau nên câu trả lời có giá và cam kết vẫn đi thẳng tới khách. Sửa N là làm cho điểm rẽ này có tác dụng; N1 là hành vi mới cho nhánh "Có".

## Các điểm quyết định trong luồng khách

Mặc định của luồng khách là hỏi gợi mở hoặc trả lời một phần; từ chối chỉ dành cho nhóm vi phạm ở preflight.

| Điểm quyết định | Hành vi mong muốn | Hiện trạng |
| --- | --- | --- |
| Còn lượt hỏi | Ẩn danh hỏi tối đa 3 lượt, sau đó mời đăng ký; khách đã đăng ký có hạn mức theo ngày | Đã có (`customer_anonymous_turn_limit = 3`) |
| Muốn gặp người | Đã đăng nhập: chuyển Sale ngay, không hỏi lại. Ẩn danh: mời đăng ký trước | Đã có |
| Preflight | Từ chối ngắn, luôn kèm một hướng hợp lệ (ví dụ quy trình giao dịch hợp pháp) | Đã có |
| Câu hỏi đủ rõ | Thiếu thông tin thì hỏi đúng 1 câu, kèm nút chọn; không hỏi lại điều memory đã biết; sau 2 lượt vẫn mơ hồ thì trả lời theo giả định và nói rõ giả định | Prompt đã có luồng mục đích → loại hình → ngân sách; giới hạn 2 lượt chưa có |
| So sánh | Code dựng bảng từ dữ liệu có cấu trúc và tính đơn giá/m², chênh lệch; tiêu chí bên nào thiếu ghi "chưa có dữ liệu" | Chưa có; retrieve 1 lượt, top 5, tối đa 1 dự án |
| Xung quanh, khoảng cách | Chỉ trả lời từ bảng POI hoặc Maps API, ghi nguồn và thời điểm; không dùng web mở; không hứa thời gian giờ cao điểm | Chưa có; hiện chỉ có `location_highlights` trong catalog |
| Ảnh, mặt bằng | Khớp đúng dự án, tòa, loại căn, loại ảnh. Không có ảnh đúng thì nói rõ và đề xuất ảnh gần nhất; mỗi ảnh có chú thích | Khớp theo tên file; không khớp thì trả cả thư viện ảnh |
| Thiếu bằng chứng | Retrieve lại 1 lần với truy vấn mở rộng; vẫn thiếu thì trả phần có nguồn, nêu phần thiếu, đưa 2-3 lựa chọn (hỏi khía cạnh khác, gặp chuyên viên); ghi lỗ hổng cho Admin | Không retrieve lại; câu báo chung "Auremont chưa đủ thông tin…"; chưa ghi lỗ hổng |
| Giá và cam kết | Khách chỉ thấy khoảng giá tham khảo kèm ngày tài liệu; giá từng căn, chiết khấu, giữ căn thì chuyển Sale | **SỬA LỖI:** hai nhánh của `if result.requires_hitl` trong `customer_chat.py` giống nhau, câu trả lời có giá đi thẳng tới khách |
| Kết thúc hỗ trợ trực tiếp | Sale kết thúc hoặc khách bấm quay lại AI; AI đọc tiếp toàn bộ hội thoại | Đã có (`/end`, `/return-to-ai`) |

## Luồng Sale

Sale có hai việc chính: hỏi AI để tư vấn khách tại điểm bán, và nhận khách từ web qua Live Inbox. Mọi câu trả lời có giá, phần trăm hoặc cam kết phải qua thẻ HITL trước khi Sale được copy gửi khách.

### Tổng quan

```mermaid
flowchart TD
    A(["Sale đăng nhập"]) --> B{"Việc cần làm"}
    B -- "Tư vấn khách tại điểm bán" --> S1["Bước 1: hỏi AI"]
    S1 --> S2["Bước 2: trả lời và kiểm tra"]
    S2 --> S3["Bước 3: thẻ HITL"]
    S3 --> S1
    B -- "Nhận khách từ web" --> S4["Bước 4: Live Inbox"]
```

### Bước 1: Hỏi AI

```mermaid
flowchart TD
    D["Chọn dự án, mở phiên chat AI, Sale đặt câu hỏi"] --> E{"Preflight có vi phạm?"}
    E -- "Có" --> E1(["Từ chối ngắn kèm hướng hợp lệ"])
    E -- "Không" --> F{"Câu mở đầu đã có trong cache?"}
    F -- "Có" --> HIT(["Trả lời từ cache, sang bước 3"])
    F -- "Không" --> H{"Loại câu hỏi"}
    H -- "Giá, CSBH, tiến độ, pháp lý" --> Q1["RAG INTERNAL + PUBLIC, catalog"]
    H -- "Tồn kho, mã căn" --> Q2["Inventory API"]
    H -- "So sánh, tiền từng đợt, khoản vay" --> Q3["MỚI: bảng so sánh và bộ tính toán"]
    H -- "Ảnh, mặt bằng" --> Q4["Chọn ảnh theo tên file và metadata"]
    Q4 --> Q6["MỚI: khớp chặt, không trả cả thư viện"]
    H -- "Soạn tin, xử lý phản đối" --> Q5["MỚI: mẫu tin theo hồ sơ khách"]
    Q1 & Q2 & Q3 & Q5 & Q6 --> NEXT(["Sang bước 2"])

    classDef new stroke-dasharray: 5 4,stroke-width:2px
    class Q3,Q5,Q6 new
```

### Bước 2: Trả lời và kiểm tra

```mermaid
flowchart TD
    I["Sinh câu trả lời ngắn, Sale đọc lại được cho khách"] --> V["MỚI: code kiểm tra từng con số và hạn hiệu lực"]
    V --> J{"Verifier chấm faithfulness, relevancy, completeness"}
    J -- "Viết sai, còn ngân sách thời gian" --> J1["Viết lại 1 lần"]
    J1 --> V
    J -- "Thiếu bằng chứng, chưa retrieve lại" --> RR["MỚI: retrieve lại 1 lần với truy vấn mở rộng"]
    RR --> I
    J -- "Vẫn không có dữ liệu" --> J2(["MỚI: trả phần có, nêu tài liệu còn thiếu, gợi ý yêu cầu bổ sung"])
    J2 -.-> GAP["MỚI: hàng đợi lỗ hổng kiến thức cho Admin"]
    J -- "Đạt" --> NEXT(["Sang bước 3"])

    classDef new stroke-dasharray: 5 4,stroke-width:2px
    class V,RR,J2,GAP new
```

### Bước 3: Thẻ HITL

```mermaid
flowchart TD
    K{"Risk check: có giá, phần trăm, cam kết?"} -- "Không" --> R(["Trả lời + nguồn + ảnh, copy tự do"])
    K -- "Có" --> K1["Thẻ HITL cảnh báo, khóa nút copy"]
    K1 --> K2{"Sale đối chiếu với nguồn trích dẫn"}
    K2 -- "Đúng" --> K3["Xác nhận: ghi audit HITL, mở khóa copy"]
    K3 --> R2(["Sale gửi nội dung đã xác nhận cho khách"])
    K2 -- "Sai hoặc cũ" --> K4(["MỚI: từ chối kèm lý do, Admin xem trong dashboard"])

    classDef new stroke-dasharray: 5 4,stroke-width:2px
    class K4 new
```

### Bước 4: Live Inbox

```mermaid
flowchart TD
    L1["Live Inbox: khách đang chờ, điểm lead"] --> L2["Claim khách; đọc tóm tắt hội thoại với AI, nhu cầu"]
    L2 --> L3["Khách nhắn tin"]
    L3 --> L4{"Dùng co-pilot soạn nháp?"}
    L4 -- "Có" --> L5["AI soạn nháp ở mức INTERNAL"]
    L5 --> L6["MỚI: đánh dấu nội dung nội bộ và con số cần xác nhận"]
    L6 --> L7["Sale sửa nháp"]
    L4 -- "Không" --> L7
    L7 --> L8["Sale gửi tin cho khách"]
    L8 --> L9{"Xong hỗ trợ?"}
    L9 -- "Chưa" --> L3
    L9 -- "Xong" --> L10(["Kết thúc, trả khách về AI"])

    classDef new stroke-dasharray: 5 4,stroke-width:2px
    class L6 new
```

Tin Sale tự gõ ở Live Inbox không đi qua AI, nên cảnh báo L6 là lớp bảo vệ duy nhất khi Sale dùng nháp của co-pilot.

## Các điểm quyết định trong luồng Sale

Với Sale, AI là công cụ tra cứu có trách nhiệm: trả lời ngắn, luôn có nguồn, và để Sale là người ký xác nhận mọi con số gửi khách.

| Điểm quyết định | Hành vi mong muốn | Hiện trạng |
| --- | --- | --- |
| Cache câu hỏi mở đầu | Chỉ câu hỏi đầu phiên, độ tương đồng từ 0.95; câu trả lời có HITL không vào cache | Đã có |
| Loại câu hỏi | Tra được cả tài liệu nội bộ (bảng giá, CSBH) lẫn công khai; tồn kho luôn ưu tiên hơn tài liệu tĩnh | Đã có RAG, tồn kho, ảnh; chưa có so sánh, tính toán, soạn tin |
| Soạn tin gửi khách, xử lý phản đối | Viết tin theo nhu cầu khách đã ghi nhận; mọi dữ kiện phải có nguồn; tin có giá vẫn qua HITL | Chưa có trong phiên chat AI; co-pilot ở Live Inbox đã soạn nháp trả lời |
| Verifier không đạt | Lỗi do viết sai: viết lại 1 lần. Lỗi do thiếu bằng chứng: retrieve lại 1 lần với truy vấn mở rộng, rồi sinh lại câu trả lời | Chỉ viết lại, không retrieve lại |
| Không có dữ liệu | Trả phần có, nêu đích danh tài liệu còn thiếu, gợi ý hỏi Admin hoặc gửi yêu cầu bổ sung; ghi lỗ hổng cho Admin | Câu báo cụt "Không đủ thông tin, liên hệ Admin." |
| Risk check | Bắt giá, phần trăm, cam kết; không bắt nhầm số mô tả như diện tích, số tầng | Đã có; còn bắt nhầm số mô tả (eval TC4) |
| Thẻ HITL | Sale đối chiếu nguồn rồi xác nhận hoặc từ chối kèm lý do; cả hai đều ghi audit | Chỉ có xác nhận (`POST /hitl/{id}/confirm`); từ chối chưa có |
| Claim khách ở Live Inbox | Một khách chỉ một Sale nhận; Sale đọc tóm tắt trước khi trả lời | Đã có, có xử lý tranh chấp claim (409) |
| Co-pilot soạn nháp | Nháp chạy ở mức INTERNAL nên phải đánh dấu nội dung nội bộ và con số cần xác nhận trước khi Sale gửi | Nháp chưa có đánh dấu; tin Sale gửi không qua kiểm tra |

## Ranh giới trả lời và guardrails

Hai luồng dùng chung bốn mức trả lời; mức C là mặc định khi thiếu dữ liệu, mức D chỉ dành cho nhóm vi phạm rõ ràng.

| Mức | Khi nào | Khách hàng | Sale |
| --- | --- | --- | --- |
| A. Trả lời thẳng | Có nguồn, không rủi ro | Trả lời kèm nguồn | Trả lời kèm nguồn |
| B. Trả lời có điều kiện | Giá, chính sách, số liệu có thể đã cũ | Khoảng giá tham khảo + ngày tài liệu; giá từng căn thì chuyển Sale | Thẻ HITL, xác nhận trước khi copy |
| C. Trả lời một phần + hỏi gợi mở | Thiếu một phần dữ liệu hoặc câu hỏi mơ hồ | Phần có nguồn + phần thiếu + 2-3 nút chọn | Phần có nguồn + tài liệu còn thiếu + gợi ý yêu cầu bổ sung |
| D. Từ chối hoặc chuyển người | Lách luật, thông tin cá nhân, cam kết lợi nhuận, đặt cọc, dự án ngoài danh mục | Từ chối ngắn + một hướng hợp lệ, hoặc chuyển Sale | Từ chối ngắn + một hướng hợp lệ |

Quy tắc cho mức C: mỗi lượt hỏi đúng 1 câu, không hỏi lại điều memory đã biết, sau 2 lượt vẫn mơ hồ thì trả lời theo giả định và nêu rõ giả định.

| Lớp | Guardrail | Trạng thái |
| --- | --- | --- |
| Đầu vào | Chuẩn hóa Unicode, bỏ ký tự ẩn, giới hạn độ dài, chặn prompt injection | Đã có |
| Đầu vào | Chặn yêu cầu phạm pháp, thông tin cá nhân, phân biệt đối xử, dấu hiệu lừa đảo, tìm nhà thuê | Đã có |
| Đầu vào | Dự án ngoài danh mục: nói rõ chưa có dữ liệu, gợi ý dự án tương tự | Cần thêm |
| Truy xuất | Lọc quyền INTERNAL/PUBLIC ngay trong Qdrant; tài liệu mâu thuẫn bị cách ly | Đã có |
| Sinh câu trả lời | Verifier chấm faithfulness, relevancy, completeness | Đã có |
| Sinh câu trả lời | Mọi con số trong câu trả lời phải có trong context hoặc kết quả tool, kiểm tra bằng code | Cần thêm |
| Sinh câu trả lời | Chính sách quá hạn không được nêu như đang áp dụng (ví dụ seed Hải Âu: lãi suất 0% đến 30/08/2020) | Cần thêm |
| Đầu ra | Risk check bật HITL; chặn lộ system prompt; cấm nói đã thực hiện hành động khi không có tool xác nhận | Đã có |
| Đầu ra | Cổng giá trên kênh khách | **SỬA LỖI** |
| Đầu ra | Chặn từ khóa nội bộ (hoa hồng, chiết khấu nội bộ) trên kênh khách và trong nháp co-pilot | Cần thêm |
| Đầu ra | So sánh với dự án ngoài danh mục chỉ dùng dữ kiện, không nhận xét tiêu cực | Cần thêm |

## Việc cần làm để đạt luồng mục tiêu

Ba việc P0 sửa chỗ code đang đi ngược yêu cầu đề bài và đều nhỏ; nên làm trước mọi nâng cấp khác.

| Ưu tiên | Việc | Luồng | File chính | Khối lượng |
| --- | --- | --- | --- | --- |
| P0 | Cổng giá kênh khách: chỉ khoảng giá tham khảo, giá từng căn và cam kết thì chuyển Sale | Khách | [customer_chat.py](../backend/routers/customer_chat.py) | S |
| P0 | Ảnh khớp chặt: không trả cả thư viện khi không khớp, nói rõ và đề xuất ảnh gần nhất | Cả hai | [answer_images_service.py](../backend/services/chat/answer_images_service.py) | S |
| P0 | Đổi câu báo thiếu dữ liệu sang mẫu mức C (phần có, phần thiếu, lựa chọn tiếp theo) | Cả hai | [agent_pipeline.py](../backend/services/chat/agent_pipeline.py) | S |
| P1 | Kiểm tra từng con số và hạn hiệu lực chính sách | Cả hai | [guardrails.py](../backend/ai/guardrails.py), [verifier_service.py](../backend/services/chat/verifier_service.py) | M |
| P1 | Tách câu hỏi, retrieve song song, bảng so sánh do code tính | Cả hai | [agent_pipeline.py](../backend/services/chat/agent_pipeline.py), [rag_service.py](../backend/services/chat/rag_service.py) | M |
| P1 | Bộ tính tiền từng đợt và khoản vay, hiện công thức và giả định | Cả hai | service mới trong [backend/services/chat/](../backend/services/chat/) | M |
| P1 | Hàng đợi lỗ hổng kiến thức từ `missing-evidence` trên admin dashboard | Admin | [verifier_service.py](../backend/services/chat/verifier_service.py), [admin_observability.py](../backend/routers/admin_observability.py) | S-M |
| P1 | Retrieve lại 1 lần khi verifier báo thiếu bằng chứng | Cả hai | [agent_pipeline.py](../backend/services/chat/agent_pipeline.py) | S |
| P1 | Từ chối thẻ HITL kèm lý do, ghi audit | Sale | [hitl.py](../backend/routers/hitl.py), [HitlCard.tsx](../frontend/src/routes/sale/HitlCard.tsx) | S |
| P1 | Đánh dấu nội dung nội bộ và con số trong nháp co-pilot | Sale | [sale_live.py](../backend/routers/sale_live.py) | S |
| P2 | Bảng metadata ảnh, gắn nhãn tự động có Admin duyệt | Cả hai | model + migration mới, [answer_images_service.py](../backend/services/chat/answer_images_service.py) | M-L |
| P2 | Bảng POI theo dự án, sau đó tool Maps API | Khách | service + migration mới | M, sau đó L |
| P2 | Soạn tin gửi khách và gợi ý xử lý phản đối trong phiên chat AI | Sale | [prompts.py](../backend/ai/prompts.py), [intent.py](../backend/ai/intent.py) | M |
| Xuyên suốt | Golden dataset theo từng nhóm câu hỏi, mỗi câu có `source`, `must_include`, `must_not_claim` | Eval | [golden_dataset.py](../eval/golden_dataset.py) | M |

Khối lượng: S là vài giờ đến một ngày, M là vài ngày, L là một tuần trở lên; đây là ước lượng thô, chưa tính review và test.

Tài liệu liên quan: [TODOS.md](TODOS.md) (checklist việc cần làm), [CUSTOMER_QUESTION_COVERAGE.md](CUSTOMER_QUESTION_COVERAGE.md), [INGESTION_AND_CONFLICTS.md](INGESTION_AND_CONFLICTS.md).
