"""A question that names two or more projects must get a passage from each, not whatever one side wins."""

from backend.core.enums import DocumentVisibility
from backend.services.chat import agent_pipeline, rag_service
from backend.services.chat.catalog_context_service import TowerContextResult


def _hit(document_id: int, text: str = "x") -> dict:
    return {"document_id": document_id, "title": f"doc{document_id}", "content": text, "score": 0.5}


def test_retrieve_per_project_interleaves_so_each_project_keeps_its_best_hit(monkeypatch):
    by_scope = {
        "a": [_hit(1, "a1"), _hit(1, "a2"), _hit(1, "a3")],
        "b": [_hit(2, "b1"), _hit(2, "b2"), _hit(2, "b3")],
    }
    asked: list[tuple[str, int]] = []

    def fake_retrieve(_query, _visibility, _project_id, top_k, *, project_ids, **_kwargs):
        asked.append((project_ids[0], top_k))
        return by_scope[project_ids[0]][:top_k]

    monkeypatch.setattr(rag_service, "retrieve", fake_retrieve)

    hits = rag_service.retrieve_per_project("q", DocumentVisibility.INTERNAL, [["a"], ["b"]], top_k=5)

    assert [hit["content"] for hit in hits] == ["a1", "b1", "a2", "b2", "a3"]
    assert asked == [("a", 3), ("b", 3)]


def test_retrieve_per_project_drops_a_chunk_both_projects_returned(monkeypatch):
    shared = _hit(7, "same chunk")
    monkeypatch.setattr(rag_service, "retrieve", lambda *_a, **_kw: [shared, _hit(8, "other")])

    hits = rag_service.retrieve_per_project("q", DocumentVisibility.INTERNAL, [["a"], ["b"]], top_k=5)

    assert [hit["content"] for hit in hits] == ["same chunk", "other"]


def test_retrieve_per_project_with_no_scope_returns_nothing():
    assert rag_service.retrieve_per_project("q", DocumentVisibility.INTERNAL, []) == []


def _run_retrieve(monkeypatch, state: dict) -> dict:
    monkeypatch.setattr(
        agent_pipeline.catalog_context_service, "resolve_tower_context", lambda *_a, **_kw: TowerContextResult()
    )
    monkeypatch.setattr(agent_pipeline.answer_images_service, "resolve_project_id", lambda *_a, **_kw: None)
    base = {"query": "So sánh chính sách vay hai dự án", "project_id": None, "db": object()}
    return agent_pipeline._retrieve({**base, **state})


def test_two_named_projects_are_searched_one_at_a_time(monkeypatch):
    calls: dict = {}

    def fake_split(_query, _clearance, scopes, top_k, **kwargs):
        calls["scopes"] = scopes
        calls["top_k"] = top_k
        calls["excluded"] = kwargs.get("excluded_project_ids")
        return [_hit(1), _hit(2)]

    def forbidden(*_a, **_kw):
        raise AssertionError("a comparison must not fall back to one open search when the split found hits")

    monkeypatch.setattr(agent_pipeline, "retrieve_per_project", fake_split)
    monkeypatch.setattr(agent_pipeline, "retrieve", forbidden)

    result = _run_retrieve(
        monkeypatch, {"resolved_project_ids": ["the-beverly", "the-zurich"], "excluded_project_ids": ["zenpark"]}
    )

    assert calls == {"scopes": [["the-beverly"], ["the-zurich"]], "top_k": 5, "excluded": ["zenpark"]}
    assert [hit["document_id"] for hit in result["retrieved_docs"]] == [1, 2]


def test_more_projects_than_the_split_limit_use_one_filtered_search(monkeypatch):
    seen: dict = {}

    def fake_retrieve(_query, _clearance, project_id, _top_k, **kwargs):
        seen["project_id"] = project_id
        seen["project_ids"] = kwargs["project_ids"]
        return [_hit(1)]

    monkeypatch.setattr(agent_pipeline, "retrieve", fake_retrieve)
    monkeypatch.setattr(
        agent_pipeline,
        "retrieve_per_project",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("too many projects to split")),
    )
    names = ["p1", "p2", "p3", "p4"]

    _run_retrieve(monkeypatch, {"resolved_project_ids": names})

    assert seen == {"project_id": None, "project_ids": names}


def test_a_comparison_with_no_linked_documents_falls_back_to_an_open_search(monkeypatch):
    searches: list[object] = []

    def fake_retrieve(_query, _clearance, _project_id, _top_k, **kwargs):
        searches.append(kwargs.get("project_ids"))
        return [_hit(9)]

    monkeypatch.setattr(agent_pipeline, "retrieve_per_project", lambda *_a, **_kw: [])
    monkeypatch.setattr(agent_pipeline, "retrieve", fake_retrieve)

    result = _run_retrieve(monkeypatch, {"resolved_project_ids": ["a", "b"]})

    assert searches == [None]
    assert [hit["document_id"] for hit in result["retrieved_docs"]] == [9]


def test_a_single_named_project_still_uses_one_filtered_search(monkeypatch):
    seen: dict = {}

    def fake_retrieve(_query, _clearance, project_id, _top_k, **kwargs):
        seen["project_id"] = project_id
        seen["project_ids"] = kwargs["project_ids"]
        return [_hit(1)]

    monkeypatch.setattr(agent_pipeline, "retrieve", fake_retrieve)
    monkeypatch.setattr(
        agent_pipeline,
        "retrieve_per_project",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("one project needs no split")),
    )

    _run_retrieve(monkeypatch, {"project_id": "the-beverly", "resolved_project_ids": ["the-beverly"]})

    assert seen == {"project_id": "the-beverly", "project_ids": ["the-beverly"]}
