"""Questions that need two passages are split into dependent search steps; everything else is untouched."""

import pytest

from backend.core.config import get_settings
from backend.core.enums import DocumentVisibility
from backend.services.chat import agent_pipeline, query_planner, rag_service
from backend.services.chat.catalog_context_service import TowerContextResult
from backend.services.chat.query_planner import PlanStep, QueryPlan

TWO_PART = "Dự án có tháp đồng hồ thì vay 70% ân hạn đến khi nào?"


@pytest.fixture(autouse=True)
def _fresh_cache():
    query_planner.clear_cache()
    yield
    query_planner.clear_cache()


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (TWO_PART, True),
        ("Dự án nào có bể bơi 50m, và căn 1 phòng ngủ giá bao nhiêu?", True),
        ("Mình có khoảng 5 tỷ, mua được căn hộ 3 phòng ngủ nào?", False),  # a comma is a pause, not a joiner
        ("Căn 1 phòng ngủ từ 2,5 đến 3 tỷ", False),  # ...and the decimal mark in a budget
        ("Giá bao nhiêu?", False),  # too short to be two requests
        ("Chủ đầu tư The Palma là ai vậy bạn", False),  # nothing joins two requests
        ("", False),
    ],
)
def test_needs_planning_only_for_questions_that_join_two_requests(query, expected):
    assert query_planner.needs_planning(query) is expected


def _plan(*steps: tuple[str, bool]) -> QueryPlan:
    return QueryPlan(steps=[PlanStep(query=q, depends_on_previous=dep) for q, dep in steps])


def test_plan_query_returns_the_llms_steps(monkeypatch):
    monkeypatch.setattr(
        query_planner,
        "generate_json",
        lambda *_a, **_kw: _plan(("Dự án nào có tháp đồng hồ", False), ("Vay 70% ân hạn đến khi nào", True)),
    )

    steps = query_planner.plan_query(TWO_PART)

    assert [(s.query, s.depends_on_previous) for s in steps] == [
        ("Dự án nào có tháp đồng hồ", False),
        ("Vay 70% ân hạn đến khi nào", True),
    ]


def test_plan_query_asks_the_llm_once_per_question(monkeypatch):
    calls = []

    def fake(*_a, **_kw):
        calls.append(1)
        return _plan(("a", False), ("b", True))

    monkeypatch.setattr(query_planner, "generate_json", fake)

    query_planner.plan_query(TWO_PART)
    query_planner.plan_query(TWO_PART)

    assert len(calls) == 1


def test_a_question_that_cannot_be_multi_step_never_reaches_the_llm(monkeypatch):
    def forbidden(*_a, **_kw):
        raise AssertionError("the LLM must not be called for a short question")

    monkeypatch.setattr(query_planner, "generate_json", forbidden)

    assert [s.query for s in query_planner.plan_query("Giá bao nhiêu?")] == ["Giá bao nhiêu?"]


def test_force_bypasses_the_gate(monkeypatch):
    monkeypatch.setattr(query_planner, "generate_json", lambda *_a, **_kw: _plan(("x", False), ("y", True)))

    assert len(query_planner.plan_query("Giá bao nhiêu?", force=True)) == 2


@pytest.mark.parametrize("answer", [None, QueryPlan(steps=[]), QueryPlan(steps=[PlanStep(query="only one")])])
def test_an_unusable_plan_means_one_step(monkeypatch, answer):
    monkeypatch.setattr(query_planner, "generate_json", lambda *_a, **_kw: answer)

    assert [s.query for s in query_planner.plan_query(TWO_PART)] == [TWO_PART]


def test_an_llm_failure_means_one_step_not_an_error(monkeypatch):
    def boom(*_a, **_kw):
        raise RuntimeError("quota exhausted")

    monkeypatch.setattr(query_planner, "generate_json", boom)

    assert [s.query for s in query_planner.plan_query(TWO_PART)] == [TWO_PART]


def test_plan_is_capped_at_three_steps(monkeypatch):
    monkeypatch.setattr(query_planner, "generate_json", lambda *_a, **_kw: _plan(*[(f"s{i}", i > 0) for i in range(6)]))

    assert len(query_planner.plan_query(TWO_PART)) == 3


# --------------------------------------------------------------------------- retrieve_hops


def _hit(document_id: int, project_id: str | None, text: str) -> dict:
    return {"document_id": document_id, "title": f"d{document_id}", "content": text, "project_id": project_id}


def test_a_dependent_step_is_filtered_to_the_project_the_first_step_found(monkeypatch):
    scopes: list[object] = []

    def fake_retrieve(query, _visibility, _project_id, _top_k, *, project_ids=None, **_kw):
        scopes.append(project_ids)
        if query == "which project":
            return [_hit(1, "the-zurich", "clock tower"), _hit(2, "the-paris", "other")]
        return [_hit(3, "the-zurich", "loan terms")]

    monkeypatch.setattr(rag_service, "retrieve", fake_retrieve)

    hits = rag_service.retrieve_hops(
        [("which project", False), ("loan terms", True)], DocumentVisibility.INTERNAL, top_k=5
    )

    assert scopes == [None, ["the-zurich"]]
    assert [hit["content"] for hit in hits] == ["clock tower", "loan terms", "other"]


def test_a_dependent_step_is_unfiltered_when_the_first_hit_has_no_project(monkeypatch):
    scopes: list[object] = []

    def fake_retrieve(_query, _visibility, _project_id, _top_k, *, project_ids=None, **_kw):
        scopes.append(project_ids)
        return [_hit(1, None, "unlinked")]

    monkeypatch.setattr(rag_service, "retrieve", fake_retrieve)

    rag_service.retrieve_hops([("a", False), ("b", True)], DocumentVisibility.INTERNAL)

    assert scopes == [None, None]


def test_an_independent_step_is_never_filtered(monkeypatch):
    scopes: list[object] = []

    def fake_retrieve(_query, _visibility, _project_id, _top_k, *, project_ids=None, **_kw):
        scopes.append(project_ids)
        return [_hit(1, "the-zurich", "x")]

    monkeypatch.setattr(rag_service, "retrieve", fake_retrieve)

    rag_service.retrieve_hops([("a", False), ("b", False)], DocumentVisibility.INTERNAL)

    assert scopes == [None, None]


# --------------------------------------------------------------------------- pipeline wiring


def _run_retrieve(monkeypatch, *, enabled: bool, state: dict | None = None) -> dict:
    monkeypatch.setattr(get_settings(), "query_decomposition_enabled", enabled)
    monkeypatch.setattr(
        agent_pipeline.catalog_context_service, "resolve_tower_context", lambda *_a, **_kw: TowerContextResult()
    )
    monkeypatch.setattr(agent_pipeline.answer_images_service, "resolve_project_id", lambda *_a, **_kw: None)
    base = {"query": TWO_PART, "project_id": None, "db": object(), "resolved_project_ids": []}
    return agent_pipeline._retrieve({**base, **(state or {})})


def test_a_planned_question_is_searched_in_hops(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(
        agent_pipeline.query_planner,
        "plan_query",
        lambda q: [PlanStep(query="p1"), PlanStep(query="p2", depends_on_previous=True)],
    )

    def fake_hops(steps, _clearance, _top_k, **_kw):
        seen["steps"] = steps
        return [_hit(1, "p", "hop")]

    monkeypatch.setattr(agent_pipeline, "retrieve_hops", fake_hops)
    monkeypatch.setattr(
        agent_pipeline, "retrieve", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("no open search"))
    )

    result = _run_retrieve(monkeypatch, enabled=True)

    assert seen["steps"] == [("p1", False), ("p2", True)]
    assert [hit["content"] for hit in result["retrieved_docs"]] == ["hop"]


def test_the_planner_is_not_consulted_when_the_flag_is_off(monkeypatch):
    monkeypatch.setattr(
        agent_pipeline.query_planner, "plan_query", lambda q: (_ for _ in ()).throw(AssertionError("flag is off"))
    )
    monkeypatch.setattr(agent_pipeline, "retrieve", lambda *_a, **_kw: [_hit(1, None, "plain")])

    result = _run_retrieve(monkeypatch, enabled=False)

    assert [hit["content"] for hit in result["retrieved_docs"]] == ["plain"]


def test_the_planner_is_not_consulted_when_a_project_is_already_named(monkeypatch):
    monkeypatch.setattr(
        agent_pipeline.query_planner, "plan_query", lambda q: (_ for _ in ()).throw(AssertionError("named project"))
    )
    monkeypatch.setattr(agent_pipeline, "retrieve", lambda *_a, **_kw: [_hit(1, "the-zurich", "filtered")])

    result = _run_retrieve(
        monkeypatch, enabled=True, state={"project_id": "the-zurich", "resolved_project_ids": ["the-zurich"]}
    )

    assert [hit["content"] for hit in result["retrieved_docs"]] == ["filtered"]


def test_a_single_step_plan_searches_the_question_as_before(monkeypatch):
    monkeypatch.setattr(agent_pipeline.query_planner, "plan_query", lambda q: [PlanStep(query=q)])
    monkeypatch.setattr(
        agent_pipeline, "retrieve_hops", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("one step"))
    )
    monkeypatch.setattr(agent_pipeline, "retrieve", lambda *_a, **_kw: [_hit(1, None, "plain")])

    result = _run_retrieve(monkeypatch, enabled=True)

    assert [hit["content"] for hit in result["retrieved_docs"]] == ["plain"]


def test_empty_hops_fall_back_to_the_plain_search(monkeypatch):
    monkeypatch.setattr(
        agent_pipeline.query_planner,
        "plan_query",
        lambda q: [PlanStep(query="a"), PlanStep(query="b", depends_on_previous=True)],
    )
    monkeypatch.setattr(agent_pipeline, "retrieve_hops", lambda *_a, **_kw: [])
    monkeypatch.setattr(agent_pipeline, "retrieve", lambda *_a, **_kw: [_hit(1, None, "plain")])

    result = _run_retrieve(monkeypatch, enabled=True)

    assert [hit["content"] for hit in result["retrieved_docs"]] == ["plain"]


def test_the_first_hop_is_not_reranked_but_later_hops_are(monkeypatch):
    flags: list[bool] = []

    def fake_retrieve(_query, _visibility, _project_id, _top_k, *, rerank=True, **_kw):
        flags.append(rerank)
        return [_hit(len(flags), "the-zurich", f"hit{len(flags)}")]

    monkeypatch.setattr(rag_service, "retrieve", fake_retrieve)

    rag_service.retrieve_hops([("a", False), ("b", True), ("c", True)], DocumentVisibility.INTERNAL)

    assert flags == [False, True, True]


def test_a_caller_can_decline_the_paid_rerank(monkeypatch):
    called = []
    monkeypatch.setattr(rag_service.settings, "rerank_enabled", True)
    monkeypatch.setattr(rag_service, "rerank_is_misconfigured", lambda: False)
    monkeypatch.setattr(rag_service, "_rerank_with_provider", lambda *_a: called.append(1) or None)
    hits = [{"content": f"c{i}", "score": 1 - i / 10} for i in range(8)]

    declined = rag_service._rerank("q", hits, fused=True, top_k=5, allow_provider=False)
    assert called == []
    assert [h["content"] for h in declined] == [h["content"] for h in hits]

    rag_service._rerank("q", hits, fused=True, top_k=5)
    assert called == [1]
