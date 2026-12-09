"""The "level C" reply: what we have, what is missing, and what to do next.

When the verifier declines a draft (or retries run out of time) the pipeline used to answer
with one fixed line - "Không đủ thông tin, liên hệ Admin." - which tells the asker nothing
about what was found, what is absent, or what to try. `docs/USER_FLOWS.md` defines level C
instead: the sourced part, the missing part, and 2-3 next options. For a Sale the missing
part names the document to ask for; for a customer it stays in plain words.

Built from the question and the retrieved documents' titles, with no model call: the decline
path has already spent its latency budget, and a template cannot invent a fact. Document
titles are the only "sourced" content named - never a figure from a chunk - so nothing here
can leak a price or a commitment to a customer, which the customer channel's gate forbids.
"""

import re
from dataclasses import dataclass

from backend.utils.text import strip_diacritics

# Every level-C reply starts with one of these, so a stored message can be recognised later
# (the Sale chat does not replay them as context) without matching the whole varying text.
LEAD_INTERNAL = "Chưa đủ dữ liệu để trả lời đầy đủ câu này."
LEAD_PUBLIC = "Mình chưa đủ thông tin để trả lời trọn vẹn câu này."

HUMAN_HANDOFF_REPLY = "Gặp tư vấn viên"
_MAX_SOURCES = 2


def is_partial_answer(text: str) -> bool:
    return text.startswith((LEAD_INTERNAL, LEAD_PUBLIC))


@dataclass(frozen=True)
class _Topic:
    key: str
    pattern: re.Pattern[str]
    document: str  # what a Sale should ask Admin to upload
    missing_for_customer: str
    # Questions that this topic's public documents can usually answer instead; "{p}" is the project.
    alternatives: tuple[str, ...]


def _topic(key: str, pattern: str, document: str, missing: str, *alternatives: str) -> _Topic:
    return _Topic(key, re.compile(pattern), document, missing, alternatives)


# First match wins, so the narrower topics sit above the broad ones.
_TOPICS: tuple[_Topic, ...] = (
    _topic(
        "legal",
        r"phap ly|so hong|so do|giay to|hop dong|quy hoach",
        "tài liệu pháp lý",
        "thông tin pháp lý chi tiết",
        "{p} có những tiện ích gì?",
        "Cho mình biết tổng quan về {p}",
    ),
    _topic(
        "policy",
        r"chinh sach|chiet khau|uu dai|khuyen mai|thanh toan|vay|lai suat|tien do thanh toan|dot thanh toan",
        "chính sách bán hàng và tiến độ thanh toán",
        "chính sách bán hàng chi tiết",
        "Khoảng giá tham khảo của {p}",
        "Cho mình biết tổng quan về {p}",
    ),
    _topic(
        "price",
        r"\bgia\b|bang gia|bao nhieu tien|\bty\b|\btrieu\b",
        "bảng giá",
        "mức giá chi tiết",
        "Khoảng giá tham khảo của {p}",
        "Các loại căn của {p} có diện tích bao nhiêu?",
    ),
    _topic(
        "layout",
        r"mat bang|dien tich|loai can|phong ngu|\b\d\s?pn\b|thiet ke|huong",
        "mặt bằng và danh mục loại căn",
        "thông tin mặt bằng và loại căn",
        "Các loại căn của {p} có diện tích bao nhiêu?",
        "{p} có những tiện ích gì?",
    ),
    _topic(
        "handover",
        r"ban giao|hoan thanh|khi nao|bao gio",
        "giới thiệu dự án (tiến độ và thời gian bàn giao)",
        "mốc thời gian bàn giao",
        "Cho mình biết tổng quan về {p}",
        "{p} có những tiện ích gì?",
    ),
    _topic(
        "amenity",
        r"tien ich|vi tri|ha tang|truong|benh vien|giao thong|gan\b|xung quanh|view",
        "giới thiệu dự án (vị trí, tiện ích)",
        "thông tin về vị trí và tiện ích",
        "Cho mình biết tổng quan về {p}",
        "Các loại căn của {p} có diện tích bao nhiêu?",
    ),
)
_DEFAULT_TOPIC = _topic(
    "general",
    r"",
    "giới thiệu dự án",
    "thông tin này",
    "Cho mình biết tổng quan về {p}",
    "{p} có những tiện ích gì?",
)


def topic_of(query: str) -> _Topic:
    normalized = strip_diacritics(query).lower()
    return next((topic for topic in _TOPICS if topic.pattern.search(normalized)), _DEFAULT_TOPIC)


def source_labels(docs: list[dict], *, with_page: bool) -> list[str]:
    """Up to two distinct retrieved document titles, with the page for a Sale."""
    labels: list[str] = []
    for doc in docs:
        title = str(doc.get("title") or "").strip()
        if not title:
            continue
        label = f"{title} (tr. {doc['page']})" if with_page and doc.get("page") else title
        if label not in labels:
            labels.append(label)
        if len(labels) == _MAX_SOURCES:
            break
    return labels


def build_customer_reply(query: str, *, project: str | None, docs: list[dict]) -> tuple[str, list[str]]:
    """Reply text plus 2-3 quick replies for a customer; no figure from any document."""
    topic = topic_of(query)
    subject = project or "các dự án của Auremont"
    sources = source_labels(docs, with_page=False)

    if sources:
        have = f"Mình có tài liệu về {subject} ({'; '.join(sources)}), nhưng chưa có đoạn nào nói rõ ý bạn hỏi."
    else:
        have = f"Mình chưa tìm thấy tài liệu nào của {subject} khớp với câu hỏi này."

    message = "\n\n".join(
        (
            LEAD_PUBLIC,
            f"Đã có: {have}",
            f"Còn thiếu: {topic.missing_for_customer} trong tài liệu mình đang có.",
            "Bạn chọn một hướng bên dưới nhé, hoặc nhắn thêm để mình tìm tiếp.",
        )
    )

    placeholder = project or "dự án bạn quan tâm"
    replies = [alternative.format(p=placeholder) for alternative in topic.alternatives]
    return message, [*replies, HUMAN_HANDOFF_REPLY]


def build_sale_reply(query: str, *, project: str | None, docs: list[dict]) -> str:
    """Reply text for a Sale: the sourced part, the document that is missing, next steps."""
    topic = topic_of(query)
    subject = project or "dự án đang hỏi"
    sources = source_labels(docs, with_page=True)

    have = (
        f"{'; '.join(sources)} - chỉ có thông tin chung, chưa trả lời được ý hỏi."
        if sources
        else "chưa có tài liệu nào khớp với câu hỏi."
    )
    alternative = topic.alternatives[0].format(p=subject)

    return "\n\n".join(
        (
            LEAD_INTERNAL,
            f"Đã có nguồn: {have}",
            f"Còn thiếu: {topic.document} của {subject}.",
            "Có thể làm tiếp:\n"
            f"1. Nhờ Admin tải lên {topic.document} của {subject}.\n"
            f'2. Hỏi lại theo hướng có tài liệu: "{alternative}".\n'
            "3. Nếu khách cần ngay, cho khách khoảng tham khảo từ catalogue công khai và hẹn xác nhận sau.",
        )
    )
