"""Admin-editable configuration: GET/PUT /api/v1/admin/config and the override loader."""

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient, models
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core import llm_router
from backend.core import qdrant_client as qdrant_module
from backend.core.config import settings
from backend.core.deps import get_current_user
from backend.core.enums import UserRole
from backend.core.mysql_client import Base, get_db
from backend.main import app
from backend.models.app_setting import AppSetting
from backend.models.user import User
from backend.services import runtime_settings_service as config_service

URL = "/api/v1/admin/config"


@pytest.fixture(autouse=True)
def _restore_settings():
    """The service writes straight onto the process-wide `settings`; put every value back."""
    saved = {key: getattr(settings, key) for key in config_service.FIELDS}
    yield
    for key, value in saved.items():
        setattr(settings, key, value)
    llm_router.reset_breakers()


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    app.dependency_overrides[get_db] = lambda: session
    yield session
    app.dependency_overrides.clear()
    session.close()
    Base.metadata.drop_all(bind=engine)


def _login(role: UserRole = UserRole.ADMIN) -> TestClient:
    user = User(id=1, username="admin", email="admin@example.com", hashed_password="x", role=role)
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


@pytest.fixture
def admin(db):
    return _login()


def _field(body: dict, key: str) -> dict:
    return next(f for g in body["groups"] for f in g["fields"] if f["key"] == key)


def _put(client, **payload):
    return client.put(URL, json=payload)


def test_only_admins_can_read_or_change_config(db):
    client = _login(UserRole.SALE)

    assert client.get(URL).status_code == 403
    assert _put(client, values={"openai_model": "x"}).status_code == 403


def test_get_never_returns_a_secret_only_whether_it_is_set(admin, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-very-secret-1234")
    monkeypatch.setattr(settings, "deepseek_api_key", "")

    response = admin.get(URL)

    assert "sk-very-secret-1234" not in response.text
    assert _field(response.json(), "openai_api_key")["value"] == {"is_set": True, "preview": "…1234"}
    assert _field(response.json(), "deepseek_api_key")["value"] == {"is_set": False, "preview": ""}


def test_plain_setting_applies_immediately_and_is_persisted(admin, db):
    response = _put(admin, values={"rag_max_context_chars": 8000, "hybrid_search_enabled": False})

    assert response.status_code == 200, response.text
    assert "rag_max_context_chars" in response.json()["changed"]
    assert settings.rag_max_context_chars == 8000
    assert db.get(AppSetting, "rag_max_context_chars").value == "8000"
    assert _field(response.json()["config"], "rag_max_context_chars")["source"] == "db"


def test_secret_is_encrypted_at_rest_and_blank_keeps_it(admin, db):
    _put(admin, values={"openai_api_key": "  sk-new-key-9876\n"})

    row = db.get(AppSetting, "openai_api_key")
    assert settings.openai_api_key == "sk-new-key-9876"  # pasted whitespace is trimmed
    assert row.is_secret and "sk-new-key-9876" not in row.value
    assert config_service._decrypt(row.value) == "sk-new-key-9876"

    response = _put(admin, values={"openai_api_key": ""})
    assert response.json()["changed"] == []
    assert settings.openai_api_key == "sk-new-key-9876"


def test_clear_blanks_a_secret(admin):
    _put(admin, values={"openai_api_key": "sk-new-key-9876"})

    response = _put(admin, clear=["openai_api_key"])

    assert settings.openai_api_key == ""
    assert _field(response.json()["config"], "openai_api_key")["value"]["is_set"] is False


def test_invalid_values_are_rejected_and_nothing_is_applied(admin, db):
    before = settings.rag_max_context_chars

    response = _put(admin, values={"rag_max_context_chars": 5})

    assert response.status_code == 422
    assert "Số ký tự ngữ cảnh tối đa" in response.json()["detail"]
    assert settings.rag_max_context_chars == before
    assert db.get(AppSetting, "rag_max_context_chars") is None


def test_unknown_llm_provider_is_rejected(admin):
    response = _put(admin, values={"llm_provider_order": "openai,claude"})

    assert response.status_code == 422
    assert "Provider không hợp lệ" in response.json()["detail"]


@pytest.mark.parametrize(
    "values",
    [
        {"qdrant_collection": "bad name!"},
        {"embedding_provider": "cohere"},
        {"embedding_dimensions": 0},
        {"customer_anonymous_daily_limit": "many"},
        {"openai_base_url": "api.openai.com"},
    ],
)
def test_bad_input_is_a_422_not_a_crash(admin, values):
    assert _put(admin, values=values).status_code == 422


def test_unknown_or_infrastructure_keys_cannot_be_edited(admin):
    for key in ("secret_key", "database_url", "minio_secret_key", "not_a_setting"):
        response = _put(admin, values={key: "x"})
        assert response.status_code == 422, key


def test_only_secrets_can_be_cleared(admin):
    assert _put(admin, clear=["openai_model"]).status_code == 422


def test_reset_drops_the_override_and_restores_the_environment_value(admin, db, monkeypatch):
    monkeypatch.setenv("RAG_MAX_CONTEXT_CHARS", "12000")
    _put(admin, values={"rag_max_context_chars": 8000})

    response = _put(admin, reset=["rag_max_context_chars"])

    assert response.status_code == 200, response.text
    assert settings.rag_max_context_chars == 12_000
    assert db.get(AppSetting, "rag_max_context_chars") is None


def test_changing_llm_settings_resets_circuit_breakers(admin):
    llm_router.get_breaker("openai").record_failure(llm_router.FailureKind.AUTH)
    assert llm_router.get_breaker("openai").snapshot()["state"] == "open"

    _put(admin, values={"openai_api_key": "sk-fixed-key-0000"})

    assert llm_router.get_breaker("openai").snapshot()["state"] == "closed"


def test_gemini_and_cohere_clients_are_rebuilt_after_their_keys_change(admin, monkeypatch):
    from backend.core import cohere_client, gemini_client

    monkeypatch.setattr(gemini_client, "_client", object())
    monkeypatch.setattr(cohere_client, "_client", object())

    _put(admin, values={"GEMINI_API_KEY": "AIza-new-key-0000", "cohere_api_key": "co-new-key-0000"})

    assert gemini_client._client is None
    assert cohere_client._client is None


def test_embedding_change_clears_memoised_query_vectors_and_semantic_cache(admin, monkeypatch):
    from backend.services.chat import cache_service

    cleared: list[str] = []
    monkeypatch.setattr(cache_service, "clear_cache", lambda: cleared.append("cache"))
    monkeypatch.setattr(config_service, "_vector_store_errors", lambda *_a: {})

    response = _put(
        admin,
        values={"embedding_provider": "local", "embedding_model": "BAAI/bge-m3", "embedding_dimensions": 1024},
    )

    assert response.status_code == 200, response.text
    assert cleared == ["cache"]


# --- vector store compatibility ------------------------------------------------------------


@pytest.fixture
def qdrant(monkeypatch):
    client = QdrantClient(":memory:")
    monkeypatch.setattr(qdrant_module, "QdrantClient", lambda **_kwargs: client)
    qdrant_module.get_qdrant_client.cache_clear()
    return client


def _populated_collection(client: QdrantClient, name: str, *, size: int, sparse: bool = True) -> None:
    client.create_collection(
        name,
        vectors_config={"dense": models.VectorParams(size=size, distance=models.Distance.COSINE)},
        sparse_vectors_config={"sparse": models.SparseVectorParams()} if sparse else None,
    )
    client.upsert(name, points=[models.PointStruct(id=1, vector={"dense": [0.1] * size}, payload={})])


def test_embedding_change_on_a_populated_collection_needs_a_new_collection_name(admin, qdrant, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_collection", "docs")
    monkeypatch.setattr(settings, "embedding_dimensions", 768)
    _populated_collection(qdrant, "docs", size=768)

    response = _put(admin, values={"embedding_model": "other-model-768"})

    assert response.status_code == 422
    assert "tên collection mới" in response.json()["detail"]
    assert settings.embedding_model != "other-model-768"


def test_dimension_mismatch_with_the_target_collection_is_rejected(admin, qdrant, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_collection", "docs")
    _populated_collection(qdrant, "docs", size=768)

    response = _put(admin, values={"embedding_dimensions": 1024})

    assert response.status_code == 422
    assert "768 chiều" in response.json()["detail"]


def test_embedding_change_with_a_fresh_collection_name_is_accepted(admin, qdrant, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_collection", "docs")
    monkeypatch.setattr(settings, "embedding_dimensions", 768)
    _populated_collection(qdrant, "docs", size=768)
    monkeypatch.setattr("backend.services.chat.cache_service.clear_cache", lambda: None)

    response = _put(
        admin,
        values={
            "embedding_provider": "local",
            "embedding_model": "BAAI/bge-m3",
            "embedding_dimensions": 1024,
            "qdrant_collection": "docs_bge_m3",
        },
    )

    assert response.status_code == 200, response.text
    assert settings.qdrant_collection == "docs_bge_m3"
    assert settings.embedding_dimensions == 1024


def test_hybrid_search_cannot_be_enabled_on_a_collection_without_bm25_vectors(admin, qdrant, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_collection", "docs")
    monkeypatch.setattr(settings, "hybrid_search_enabled", False)
    _populated_collection(qdrant, "docs", size=settings.embedding_dimensions, sparse=False)

    response = _put(admin, values={"hybrid_search_enabled": True})

    assert response.status_code == 422
    assert "BM25" in response.json()["detail"]
    assert settings.hybrid_search_enabled is False


# --- loading at startup --------------------------------------------------------------------


def test_load_overrides_applies_saved_values_and_skips_unreadable_ones(admin, db):
    _put(admin, values={"rag_max_context_chars": 7000, "openai_api_key": "sk-saved-key-4321"})
    settings.rag_max_context_chars = 12_000
    settings.openai_api_key = ""
    db.add(AppSetting(key="deepseek_api_key", value="not-a-valid-token", is_secret=True))
    db.add(AppSetting(key="removed_setting", value='"x"', is_secret=False))
    db.commit()

    applied = config_service.load_overrides(db)

    assert applied == 2
    assert settings.rag_max_context_chars == 7000
    assert settings.openai_api_key == "sk-saved-key-4321"
    assert settings.deepseek_api_key != "not-a-valid-token"
