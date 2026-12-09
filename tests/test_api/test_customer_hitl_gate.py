"""Customer self-service and Sale handoff boundaries (docs/USER_FLOWS.md, step 4).

A customer gets a reference price range with its source date, never the exact price of one
unit, a discount, a hold, a deposit, a viewing appointment or a loan plan. Those go to a Sale:
a logged-in customer enters the Live Inbox, an anonymous visitor is invited to register. The
conservative HITL risk flag stays a Sale-co-pilot concern and does not swallow a plain reference
range on this channel.
"""

import pytest
from fastapi.testclient import TestClient

from backend.core.deps import get_current_user, get_optional_current_user
from backend.core.enums import SessionChannel, SessionStatus, UserRole
from backend.core.mysql_client import get_db
from backend.main import app
from backend.models.chat_session import ChatSession
from backend.models.message import Message
from backend.models.user import User
from backend.repositories.message import create_message, list_messages_for_session
from backend.services.chat import agent_pipeline
from backend.services.chat.agent_pipeline import PipelineResult

# One question per Sale-only topic: unit price, discount, hold, deposit, appointment, loan.
SALE_ONLY_QUESTIONS = [
    "Giá căn A1-05 là bao nhiêu?",
    "Cho mình xin bảng giá chi tiết",
    "Dự án có chiết khấu không?",
    "Mình muốn giữ căn này",
    "Đặt cọc căn này như thế nào?",
    "Tôi muốn đặt lịch xem căn",
    "Có hỗ trợ vay ngân hàng không?",
]


@pytest.fixture
def customer(db_session):
    user = User(username="cust", email="cust@example.com", hashed_password="x", role=UserRole.CUSTOMER)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def as_customer(db_session):
    def _login(user: User) -> TestClient:
        app.dependency_overrides[get_db] = lambda: db_session
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_optional_current_user] = lambda: user
        return TestClient(app)

    yield _login
    app.dependency_overrides.clear()


@pytest.fixture
def anonymous_client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_optional_current_user] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


PIPELINE_CALLS: list[str] = []


def _stub_pipeline(monkeypatch, *, requires_hitl: bool, answer: str = "Giá căn 2PN là 3,6 tỷ đồng."):
    PIPELINE_CALLS.clear()

    def run(query, project_id=None, db=None, clearance=None, history=None, **_kwargs):
        PIPELINE_CALLS.append(query)
        return PipelineResult(draft_answer=answer, citations=[], verifier_score=0.9, requires_hitl=requires_hitl)

    monkeypatch.setattr(agent_pipeline, "run_pipeline", run)


def _session_for(db, customer: User) -> ChatSession:
    session = ChatSession(customer_id=customer.id, status=SessionStatus.BOT_HANDLING)
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def _latest_agent_message(db, session_id: int) -> Message:
    return (
        db.query(Message)
        .filter(Message.session_id == session_id, Message.sender == "agent")
        .order_by(Message.id.desc())
        .first()
    )


def test_anonymous_visitor_can_clear_only_their_token_owned_history(anonymous_client, db_session):
    session = ChatSession(
        visitor_token="visitor-owner-token",
        title="Tra cứu dự án",
        status=SessionStatus.WAITING_SALE,
    )
    db_session.add(session)
    db_session.commit()
    db_session.refresh(session)
    create_message(db_session, session.id, "customer", "Dự án có tiện ích gì?")

    denied = anonymous_client.delete(
        f"/api/v1/customer/sessions/{session.id}/messages",
        headers={"X-Visitor-Token": "different-token"},
    )
    cleared = anonymous_client.delete(
        f"/api/v1/customer/sessions/{session.id}/messages",
        headers={"X-Visitor-Token": "visitor-owner-token"},
    )

    assert denied.status_code == 404
    assert cleared.status_code == 204
    assert list_messages_for_session(db_session, session.id) == []
    db_session.refresh(session)
    assert session.status == SessionStatus.BOT_HANDLING
    assert session.title is None


class TestLoggedInCustomer:
    def test_a_grounded_price_answer_reaches_the_customer_without_handoff(
        self, as_customer, customer, db_session, monkeypatch
    ):
        """A price detector flag must not swallow a self-service customer answer."""
        _stub_pipeline(monkeypatch, requires_hitl=True)
        session = _session_for(db_session, customer)

        response = as_customer(customer).post(
            f"/api/v1/customer/sessions/{session.id}/messages", json={"content": "Giá căn 2PN?"}
        )

        assert response.status_code == 201, response.text
        assert "3,6 tỷ" in response.json()["content"]
        assert response.json()["status"] == SessionStatus.BOT_HANDLING

        stored = _latest_agent_message(db_session, session.id)
        assert stored.requires_hitl is False
        assert "3,6 tỷ" in stored.content

    def test_a_price_answer_does_not_enter_the_live_queue(self, as_customer, customer, db_session, monkeypatch):
        _stub_pipeline(monkeypatch, requires_hitl=True)
        session = _session_for(db_session, customer)

        as_customer(customer).post(f"/api/v1/customer/sessions/{session.id}/messages", json={"content": "Giá căn 2PN?"})

        db_session.refresh(session)
        assert session.status == SessionStatus.BOT_HANDLING
        assert session.handoff_requested_at is None

    def test_a_reference_price_range_with_its_date_reaches_the_customer(
        self, as_customer, customer, db_session, monkeypatch
    ):
        answer = "Căn 2PN có giá tham khảo từ 3,2 đến 4,1 tỷ đồng, theo tài liệu ngày 01/12/2026."
        _stub_pipeline(monkeypatch, requires_hitl=True, answer=answer)
        session = _session_for(db_session, customer)

        response = as_customer(customer).post(
            f"/api/v1/customer/sessions/{session.id}/messages", json={"content": "Giá căn 2PN khoảng bao nhiêu?"}
        )

        assert response.json()["content"] == answer
        assert response.json()["status"] == SessionStatus.BOT_HANDLING

    @pytest.mark.parametrize("question", SALE_ONLY_QUESTIONS)
    def test_sale_only_question_enters_the_live_queue_without_calling_the_ai(
        self, as_customer, customer, db_session, monkeypatch, question
    ):
        _stub_pipeline(monkeypatch, requires_hitl=False)
        session = _session_for(db_session, customer)

        response = as_customer(customer).post(
            f"/api/v1/customer/sessions/{session.id}/messages", json={"content": question}
        )

        assert response.status_code == 201, response.text
        assert response.json()["status"] == SessionStatus.WAITING_SALE
        assert response.json()["gate"] is None
        assert "chuyên viên" in response.json()["content"]
        assert PIPELINE_CALLS == []
        live = db_session.query(ChatSession).filter(ChatSession.channel == SessionChannel.LIVE).one()
        assert live.status == SessionStatus.WAITING_SALE

    @pytest.mark.parametrize(
        "draft",
        [
            "Căn A1-05 có giá 3,45 tỷ đồng.",
            "Dự án đang chiết khấu 5% cho khách thanh toán sớm.",
            "Chúng tôi cam kết giữ căn cho anh chị đến hết tuần.",
            "Ngân hàng hỗ trợ vay tới 70% giá trị căn.",
        ],
    )
    def test_a_draft_that_drifts_into_sale_only_territory_is_withheld(
        self, as_customer, customer, db_session, monkeypatch, draft
    ):
        _stub_pipeline(monkeypatch, requires_hitl=True, answer=draft)
        session = _session_for(db_session, customer)

        response = as_customer(customer).post(
            f"/api/v1/customer/sessions/{session.id}/messages", json={"content": "Cho mình hỏi về căn này"}
        )

        assert response.status_code == 201, response.text
        assert draft not in response.json()["content"]
        assert response.json()["status"] == SessionStatus.WAITING_SALE
        stored = _latest_agent_message(db_session, session.id)
        assert stored.requires_hitl is False
        assert draft not in stored.content

    def test_a_safe_answer_still_reaches_the_customer_unchanged(self, as_customer, customer, db_session, monkeypatch):
        """The gate must not swallow ordinary answers — that would be a regression too."""
        _stub_pipeline(monkeypatch, requires_hitl=False)
        session = _session_for(db_session, customer)

        response = as_customer(customer).post(
            f"/api/v1/customer/sessions/{session.id}/messages", json={"content": "Dự án ở đâu?"}
        )

        assert response.status_code == 201, response.text
        assert response.json()["content"] == "Giá căn 2PN là 3,6 tỷ đồng."
        assert response.json()["status"] == SessionStatus.BOT_HANDLING


class TestAnonymousVisitor:
    def test_a_risky_answer_is_available_to_anonymous_self_service(self, anonymous_client, db_session, monkeypatch):
        _stub_pipeline(monkeypatch, requires_hitl=True)
        created = anonymous_client.post("/api/v1/customer/sessions/anonymous")
        assert created.status_code == 201, created.text
        session_id = created.json()["session_id"]
        token = created.json()["visitor_token"]

        response = anonymous_client.post(
            f"/api/v1/customer/sessions/{session_id}/messages",
            json={"content": "Giá căn 2PN?"},
            headers={"X-Visitor-Token": token},
        )

        assert response.status_code == 201, response.text
        assert response.json()["gate"] is None
        assert response.json()["status"] == SessionStatus.BOT_HANDLING
        assert "3,6 tỷ" in response.json()["content"]

        stored = _latest_agent_message(db_session, session_id)
        assert stored.requires_hitl is False

    @pytest.mark.parametrize("question", SALE_ONLY_QUESTIONS)
    def test_sale_only_question_invites_registration_without_calling_the_ai(
        self, anonymous_client, db_session, monkeypatch, question
    ):
        _stub_pipeline(monkeypatch, requires_hitl=False)
        created = anonymous_client.post("/api/v1/customer/sessions/anonymous")
        token = created.json()["visitor_token"]
        session_id = created.json()["session_id"]

        response = anonymous_client.post(
            f"/api/v1/customer/sessions/{session_id}/messages",
            json={"content": question},
            headers={"X-Visitor-Token": token},
        )

        assert response.status_code == 201, response.text
        assert response.json()["gate"] == "closing_intent"
        assert response.json()["status"] == SessionStatus.BOT_HANDLING
        assert "đăng ký" in response.json()["content"]
        assert PIPELINE_CALLS == []
        assert db_session.query(ChatSession).filter(ChatSession.channel == SessionChannel.LIVE).count() == 0

    def test_a_draft_with_a_commitment_is_withheld_from_an_anonymous_visitor(
        self, anonymous_client, db_session, monkeypatch
    ):
        draft = "Căn A1-05 có giá 3,45 tỷ đồng."
        _stub_pipeline(monkeypatch, requires_hitl=True, answer=draft)
        created = anonymous_client.post("/api/v1/customer/sessions/anonymous")

        response = anonymous_client.post(
            f"/api/v1/customer/sessions/{created.json()['session_id']}/messages",
            json={"content": "Cho mình hỏi về căn này"},
            headers={"X-Visitor-Token": created.json()["visitor_token"]},
        )

        assert response.json()["gate"] == "closing_intent"
        assert draft not in response.json()["content"]

    @pytest.mark.parametrize(
        "question",
        ["Cho mình xem mặt bằng chi tiết", "Dự án có tiện ích gì?", "Giá căn 2PN khoảng bao nhiêu?"],
    )
    def test_self_service_questions_still_reach_the_pipeline(self, anonymous_client, monkeypatch, question):
        _stub_pipeline(monkeypatch, requires_hitl=False)
        created = anonymous_client.post("/api/v1/customer/sessions/anonymous")

        response = anonymous_client.post(
            f"/api/v1/customer/sessions/{created.json()['session_id']}/messages",
            json={"content": question},
            headers={"X-Visitor-Token": created.json()["visitor_token"]},
        )

        assert response.status_code == 201, response.text
        assert response.json()["gate"] is None
        assert [question] == PIPELINE_CALLS
