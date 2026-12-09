"""Deterministic pieces of the customer price gate: question topics, drafts and source dates."""

from datetime import date, datetime

import pytest

from backend.ai import prompts
from backend.ai.guardrails import detect_customer_gated_answer
from backend.ai.intent import sale_only_topic
from backend.models.document import Document
from backend.services.chat import agent_pipeline


@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("Giá căn A1-05 là bao nhiêu?", "unit_price"),
        ("giá căn S2.05-12", "unit_price"),
        ("giá căn số 12", "unit_price"),
        ("Cho mình xin bảng giá chi tiết", "unit_price"),
        ("Dự án có chiết khấu không?", "discount"),
        ("Mình muốn giữ căn này", "hold"),
        ("Đặt cọc căn này thế nào?", "deposit"),
        ("Tôi muốn đặt lịch xem căn", "booking"),
        ("Hẹn xem nhà mẫu khi nào được?", "booking"),
        ("Có hỗ trợ vay ngân hàng không?", "loan"),
        ("Lãi suất vay bao nhiêu?", "loan"),
        ("Phương án thanh toán chính thức thế nào?", "loan"),
        ("dat coc can nay nhu the nao", "deposit"),
    ],
)
def test_sale_only_topics_are_recognised(question, topic):
    assert sale_only_topic(question) == topic


@pytest.mark.parametrize(
    "question",
    [
        "Giá căn 2PN khoảng bao nhiêu?",
        "Giá căn hộ 3 phòng ngủ 90m2?",
        "Dự án ở đâu?",
        "Cho mình xem mặt bằng chi tiết",
        "Dự án có tiện ích gì?",
        "Chính sách thanh toán của dự án",
        "Còn căn 2PN nào trống không?",
    ],
)
def test_ordinary_questions_stay_self_service(question):
    assert sale_only_topic(question) is None


@pytest.mark.parametrize(
    "draft",
    [
        "Căn A1-05 có giá 3,45 tỷ đồng.",
        "Căn S2.05-12 hiện bán 4 tỷ.",
        "Chiết khấu 5% nếu thanh toán sớm.",
        "Chúng tôi cam kết giá này đến hết tháng.",
        "Hỗ trợ vay tới 70%.",
        "Anh chị có thể đặt cọc 50 triệu để giữ căn.",
    ],
)
def test_drafts_with_sale_only_content_are_gated(draft):
    assert detect_customer_gated_answer(draft) is True


@pytest.mark.parametrize(
    "draft",
    [
        "Căn 2PN có giá tham khảo từ 3,2 đến 4,1 tỷ đồng, theo tài liệu ngày 01/12/2026.",
        "Dự án có hồ bơi, gym và công viên nội khu.",
        "Căn A1-05 hướng Đông Nam, diện tích 72 m2.",
        "",
    ],
)
def test_reference_ranges_and_plain_facts_are_not_gated(draft):
    assert detect_customer_gated_answer(draft) is False


def test_document_blocks_show_their_date_to_the_model():
    block = prompts._format_doc(1, {"title": "Bảng giá", "content": "x", "document_date": "01/12/2026"})

    assert "[1] Bảng giá - tài liệu ngày 01/12/2026" in block


def test_document_block_without_a_date_is_unchanged():
    assert "tài liệu ngày" not in prompts._format_doc(1, {"title": "Bảng giá", "content": "x"})


def test_customer_prompt_asks_for_ranges_with_dates_and_forbids_exact_prices():
    assert "khoảng giá tham khảo" in prompts.SYSTEM_INSTRUCTION_PUBLIC
    assert "KHÔNG nêu giá chính xác" in prompts.SYSTEM_INSTRUCTION_PUBLIC
    assert "khoảng giá tham khảo" not in prompts.SYSTEM_INSTRUCTION


def test_retrieved_hits_are_stamped_with_effective_date_else_upload_date(db_session):
    dated = Document(title="a", effective_date=date(2026, 12, 1), uploaded_at=datetime(2026, 1, 5))
    undated = Document(title="b", uploaded_at=datetime(2026, 3, 9))
    db_session.add_all([dated, undated])
    db_session.commit()
    hits = [{"document_id": dated.id}, {"document_id": undated.id}, {"document_id": 999}]

    agent_pipeline._attach_document_dates(db_session, hits)

    assert hits[0]["document_date"] == "01/12/2026"
    assert hits[1]["document_date"] == "09/03/2026"
    assert "document_date" not in hits[2]


def test_dating_hits_without_a_session_is_a_no_op():
    hits = [{"document_id": 1}]

    agent_pipeline._attach_document_dates(None, hits)

    assert hits == [{"document_id": 1}]
