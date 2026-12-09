"""Level C: a decline names what was found, what is missing and what to do next."""

import re

import pytest

from backend.ai import partial_answer
from backend.core.enums import DocumentVisibility
from backend.services.chat import agent_pipeline

DOCS = [
    {"document_id": 1, "title": "CSBH The Beverly V64.pdf", "page": 3, "content": "Giá căn 2PN từ 3,6 tỷ."},
    {"document_id": 1, "title": "CSBH The Beverly V64.pdf", "page": 4, "content": "Chiết khấu 5%."},
    {"document_id": 2, "title": "Gioi thieu The Beverly.pdf", "page": 1, "content": "Tiện ích nội khu."},
]


def test_customer_reply_has_source_missing_part_and_next_options():
    message, replies = partial_answer.build_customer_reply(
        "Chính sách vay của The Beverly thế nào?", project="The Beverly", docs=DOCS
    )

    assert message.startswith(partial_answer.LEAD_PUBLIC)
    assert "Đã có:" in message and "CSBH The Beverly V64.pdf" in message
    assert "Còn thiếu: chính sách bán hàng chi tiết" in message
    assert 2 <= len(replies) <= 3 + 1
    assert partial_answer.HUMAN_HANDOFF_REPLY in replies
    assert all("The Beverly" in reply for reply in replies[:-1])


def test_customer_reply_never_quotes_chunk_content():
    """A customer must not get a figure from a document through this path (price gate)."""
    message, replies = partial_answer.build_customer_reply("Giá căn 2PN?", project="The Beverly", docs=DOCS)

    assert not re.search(r"\d+[.,]?\d*\s*(tỷ|triệu|%)", message + " ".join(replies))


def test_customer_reply_says_so_when_nothing_was_found():
    message, _ = partial_answer.build_customer_reply("Giá căn 2PN?", project=None, docs=[])

    assert "chưa tìm thấy tài liệu nào" in message


def test_customer_quick_replies_are_not_sale_only_topics():
    """The suggested follow-ups must themselves be self-service questions, not another gate."""
    from backend.ai.intent import sale_only_topic

    for query in ("Giá căn 2PN?", "Chính sách vay?", "Mặt bằng căn hộ?", "Bàn giao khi nào?", "Pháp lý dự án?"):
        _, replies = partial_answer.build_customer_reply(query, project="The Palma", docs=[])
        assert all(sale_only_topic(reply) is None for reply in replies), (query, replies)


def test_sale_reply_names_the_missing_document_and_sources_with_pages():
    message = partial_answer.build_sale_reply("Bảng giá The Beverly?", project="The Beverly", docs=DOCS)

    assert message.startswith(partial_answer.LEAD_INTERNAL)
    assert "CSBH The Beverly V64.pdf (tr. 3)" in message
    assert "Còn thiếu: bảng giá của The Beverly." in message
    assert re.search(r"^1\. Nhờ Admin tải lên bảng giá của The Beverly", message, re.MULTILINE)
    assert len(re.findall(r"^\d\. ", message, re.MULTILINE)) == 3


@pytest.mark.parametrize(
    ("query", "document"),
    [
        ("Chính sách chiết khấu thế nào?", "chính sách bán hàng và tiến độ thanh toán"),
        ("Giá căn 2PN bao nhiêu?", "bảng giá"),
        ("Diện tích căn 3PN?", "mặt bằng và danh mục loại căn"),
        ("Pháp lý dự án ra sao?", "tài liệu pháp lý"),
        ("Khi nào bàn giao?", "giới thiệu dự án (tiến độ và thời gian bàn giao)"),
        ("Dự án có gì hay?", "giới thiệu dự án"),
    ],
)
def test_topic_picks_the_document_to_ask_for(query, document):
    assert partial_answer.topic_of(query).document == document


def test_partial_answer_is_recognised_as_a_notice():
    sale = partial_answer.build_sale_reply("Giá?", project=None, docs=[])
    customer, _ = partial_answer.build_customer_reply("Giá?", project=None, docs=[])

    assert agent_pipeline.is_notice_message(sale)
    assert agent_pipeline.is_notice_message(customer)
    assert not agent_pipeline.is_notice_message("Căn 2PN từ 3,6 tỷ.")
    assert agent_pipeline.is_notice_message(agent_pipeline.INVENTORY_UNAVAILABLE_MESSAGE)


def test_low_confidence_node_builds_level_c_for_each_clearance():
    state = {"query": "Chính sách vay?", "retrieved_docs": DOCS, "quick_replies": ["from declined draft"]}

    sale = agent_pipeline._low_confidence({**state, "clearance": DocumentVisibility.INTERNAL})
    customer = agent_pipeline._low_confidence({**state, "clearance": DocumentVisibility.PUBLIC})

    assert sale["notice"].startswith(agent_pipeline.LOW_CONFIDENCE_LEAD_INTERNAL)
    assert sale["quick_replies"] == []
    assert customer["notice"].startswith(agent_pipeline.LOW_CONFIDENCE_LEAD_PUBLIC)
    assert "from declined draft" not in customer["quick_replies"]
    assert partial_answer.HUMAN_HANDOFF_REPLY in customer["quick_replies"]


def test_pipeline_result_carries_quick_replies_for_a_decline(monkeypatch):
    class _Graph:
        def invoke(self, _initial):
            return agent_pipeline._low_confidence(
                {"query": "Chính sách vay?", "retrieved_docs": DOCS, "clearance": DocumentVisibility.PUBLIC}
            )

    monkeypatch.setattr(agent_pipeline, "_get_graph", lambda: _Graph())

    result = agent_pipeline.run_pipeline("Chính sách vay?", clearance=DocumentVisibility.PUBLIC)

    assert result.draft_answer.startswith(agent_pipeline.LOW_CONFIDENCE_LEAD_PUBLIC)
    assert partial_answer.HUMAN_HANDOFF_REPLY in result.quick_replies
