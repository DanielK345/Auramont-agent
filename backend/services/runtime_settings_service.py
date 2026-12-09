"""Admin-editable configuration layered over the environment.

`Settings` is read from the environment once, but an Admin can override a curated subset of it
from the console (API keys, embedding, retrieval, chat limits, inventory API). Overrides live
in the `app_settings` table, are applied to the process-wide `settings` object at startup
(`load_overrides`) and on every save, and win over the environment. Secrets are encrypted at
rest and never returned to the browser - only whether one is set and its last characters.

Only settings registered in `GROUPS` can be edited; infrastructure (database URL, JWT secret,
MinIO credentials, Qdrant URL) deliberately stays environment-only, because a wrong value
there locks everyone out of the console that would be used to fix it.

The process is the unit of change: this app runs a single uvicorn worker. With several workers
each would need a restart (or a reload hook) to see a saved change.
"""

import base64
import hashlib
import json
import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Literal

from cryptography.fernet import Fernet, InvalidToken
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.audit import log_event
from backend.core.config import Settings, settings
from backend.models.app_setting import AppSetting

logger = logging.getLogger(__name__)

FieldKind = Literal["text", "textarea", "secret", "bool", "int", "float", "select"]
Impact = Literal["live", "reindex"]

_KNOWN_LLM_PROVIDERS = ("openai", "gemini", "deepseek")
_COLLECTION_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_apply_lock = threading.Lock()


@dataclass(frozen=True)
class FieldSpec:
    key: str  # `Settings` attribute name
    label: str
    kind: FieldKind
    help: str = ""
    options: tuple[str, ...] = ()
    min: float | None = None
    max: float | None = None
    placeholder: str = ""
    impact: Impact = "live"


@dataclass(frozen=True)
class GroupSpec:
    id: str
    title: str
    description: str
    fields: tuple[FieldSpec, ...]


GROUPS: tuple[GroupSpec, ...] = (
    GroupSpec(
        "llm",
        "Mô hình LLM",
        "Chuỗi dự phòng thử lần lượt theo thứ tự bên dưới; provider không có khóa API sẽ bị bỏ qua.",
        (
            FieldSpec(
                "llm_provider_order",
                "Thứ tự dự phòng",
                "text",
                "Danh sách cách nhau bởi dấu phẩy: openai, gemini, deepseek.",
            ),
            FieldSpec("openai_api_key", "OpenAI API key", "secret", placeholder="sk-..."),
            FieldSpec("openai_model", "OpenAI model", "text"),
            FieldSpec(
                "openai_base_url", "OpenAI base URL", "text", "Đổi nếu dùng proxy hoặc dịch vụ tương thích OpenAI."
            ),
            FieldSpec("GEMINI_API_KEY", "Gemini API key", "secret", placeholder="AIza..."),
            FieldSpec(
                "gemini_model_accurate", "Gemini - model trả lời", "text", "Model tạo câu trả lời cho người dùng."
            ),
            FieldSpec(
                "gemini_model_fast", "Gemini - model nhanh", "text", "Verifier và chấm điểm lead trên luồng chat."
            ),
            FieldSpec(
                "gemini_model_background",
                "Gemini - model nền",
                "text",
                "Phân loại tài liệu, phát hiện mâu thuẫn, tóm tắt.",
            ),
            FieldSpec("deepseek_api_key", "DeepSeek API key", "secret", placeholder="sk-..."),
            FieldSpec("deepseek_model", "DeepSeek model", "text"),
            FieldSpec("deepseek_base_url", "DeepSeek base URL", "text"),
            FieldSpec(
                "llm_breaker_failure_threshold",
                "Ngưỡng lỗi liên tiếp",
                "int",
                "Số lần lỗi tạm thời liên tiếp trước khi tạm ngắt một provider.",
                min=1,
                max=100,
            ),
            FieldSpec(
                "llm_breaker_recovery_seconds",
                "Thời gian ngắt tạm thời (giây)",
                "float",
                "Sau khoảng này provider được thử lại một lần.",
                min=1,
                max=3600,
            ),
            FieldSpec(
                "llm_breaker_auth_cooldown_seconds",
                "Thời gian ngắt khi sai khóa (giây)",
                "float",
                "Khóa bị từ chối không tự hết lỗi nên chờ lâu hơn.",
                min=1,
                max=86400,
            ),
        ),
    ),
    GroupSpec(
        "embedding",
        "Embedding",
        "Vector của các model khác nhau không so sánh được. Đổi provider, model hoặc số chiều thì phải dùng tên "
        "collection Qdrant mới rồi nạp lại toàn bộ tài liệu.",
        (
            FieldSpec(
                "embedding_provider", "Provider", "select", options=("local", "openai", "gemini"), impact="reindex"
            ),
            FieldSpec(
                "embedding_model",
                "Model",
                "text",
                "Ví dụ BAAI/bge-m3, text-embedding-3-small, gemini-embedding-001.",
                impact="reindex",
            ),
            FieldSpec(
                "embedding_dimensions",
                "Số chiều (dimensions)",
                "int",
                "bge-m3: 1024 - OpenAI 3-small: tối đa 1536 - Gemini: 768.",
                min=8,
                max=8192,
                impact="reindex",
            ),
            FieldSpec(
                "embedding_base_url",
                "Base URL (provider local)",
                "text",
                "Máy chủ tương thích OpenAI, ví dụ http://embeddings:80/v1.",
                impact="reindex",
            ),
            FieldSpec("embedding_api_key", "API key (provider local, nếu cần)", "secret"),
            FieldSpec(
                "embedding_query_prefix",
                "Tiền tố câu hỏi",
                "text",
                "Chỉ cần cho một số model, ví dụ họ e5 dùng 'query: '.",
                impact="reindex",
            ),
            FieldSpec(
                "embedding_document_prefix",
                "Tiền tố tài liệu",
                "text",
                "Ví dụ họ e5 dùng 'passage: '.",
                impact="reindex",
            ),
            FieldSpec("embedding_timeout_seconds", "Timeout (giây)", "float", min=1, max=300),
            FieldSpec(
                "qdrant_collection",
                "Tên collection Qdrant",
                "text",
                "Đổi cùng lúc với embedding để không trộn vector cũ và mới.",
                impact="reindex",
            ),
        ),
    ),
    GroupSpec(
        "security",
        "Bảo mật tài liệu",
        "Quét prompt injection và giới hạn khi tải tài liệu lên.",
        (
            FieldSpec(
                "document_security_block_threshold",
                "Mức chặn",
                "select",
                "warning: chặn từ cảnh báo - high_risk: chỉ chặn rủi ro cao - disabled: không chặn.",
                options=("warning", "high_risk", "disabled"),
            ),
            FieldSpec("document_security_max_findings", "Số phát hiện tối đa mỗi tài liệu", "int", min=1, max=200),
            FieldSpec(
                "document_security_excerpt_context_chars", "Số ký tự ngữ cảnh quanh phát hiện", "int", min=20, max=500
            ),
            FieldSpec(
                "upload_max_bytes",
                "Dung lượng tải lên tối đa (byte)",
                "int",
                "20971520 = 20 MB.",
                min=1024,
                max=524_288_000,
            ),
        ),
    ),
    GroupSpec(
        "hybrid",
        "Tìm kiếm lai",
        "Kết hợp vector ngữ nghĩa với BM25 (từ khóa) bằng RRF. Bật khi collection đã được nạp kèm vector BM25.",
        (
            FieldSpec(
                "hybrid_search_enabled",
                "Bật tìm kiếm lai",
                "bool",
                "Khi embedding lỗi, truy xuất tự rơi về chỉ BM25 nếu tùy chọn này đang bật.",
            ),
        ),
    ),
    GroupSpec(
        "chunk_context",
        "Tiêu đề ngữ cảnh cho chunk",
        "Gắn tên tài liệu và tên phân khu vào đầu mỗi chunk khi tạo embedding và BM25. Mặc định tắt vì câu hỏi "
        "nêu dự án đã được lọc theo project_id; bật khi tài liệu chưa gắn với dự án nào. Đổi tùy chọn này cần "
        "nạp lại (reindex) tài liệu đã có.",
        (
            FieldSpec(
                "chunk_context_header_enabled",
                "Bật tiêu đề ngữ cảnh",
                "bool",
                impact="reindex",
            ),
        ),
    ),
    GroupSpec(
        "query_decomposition",
        "Tách câu hỏi nhiều bước",
        "Với câu hỏi không nêu dự án nhưng cần hai đoạn tài liệu (ví dụ 'dự án có tháp đồng hồ thì vay ân hạn "
        "đến khi nào'), một lần gọi LLM tách câu thành các bước: bước đầu tìm dự án, bước sau chỉ tìm trong dự án "
        "đó. Thêm một lần gọi LLM cho câu có vẻ hai vế; lỗi thì tìm như bình thường.",
        (
            FieldSpec("query_decomposition_enabled", "Bật tách câu hỏi", "bool"),
            FieldSpec("query_decomposition_timeout_seconds", "Timeout (giây)", "float", min=0.5, max=30),
        ),
    ),
    GroupSpec(
        "rerank",
        "Rerank",
        "Sắp xếp lại kết quả tìm được. Cohere cần khóa API, local dùng máy chủ bge-reranker-v2-m3 "
        "(docker compose --profile reranker). Bật mà thiếu khóa Cohere thì bị bỏ qua.",
        (
            FieldSpec("rerank_enabled", "Bật rerank", "bool"),
            FieldSpec(
                "rerank_provider",
                "Nguồn rerank",
                "select",
                "cohere: dịch vụ Cohere - local: máy chủ bge-reranker-v2-m3 tự chạy.",
                options=("cohere", "local"),
            ),
            FieldSpec("rerank_base_url", "Địa chỉ máy chủ local", "text", "Ví dụ http://reranker:80."),
            FieldSpec("rerank_local_timeout_seconds", "Timeout local (giây)", "float", min=0.5, max=60),
            FieldSpec("cohere_api_key", "Cohere API key", "secret"),
            FieldSpec("cohere_rerank_model", "Model rerank", "text"),
            FieldSpec("cohere_rerank_timeout_seconds", "Timeout (giây)", "float", min=0.1, max=30),
        ),
    ),
    GroupSpec(
        "context",
        "Chọn ngữ cảnh",
        "Cách chọn và cắt đoạn tài liệu đưa vào prompt.",
        (
            FieldSpec("rag_max_context_chars", "Số ký tự ngữ cảnh tối đa", "int", min=1000, max=100_000),
            FieldSpec(
                "rag_duplicate_similarity_threshold",
                "Ngưỡng loại đoạn trùng",
                "float",
                "Hai đoạn giống nhau hơn mức này thì chỉ giữ một (0.5 - 1).",
                min=0.5,
                max=1,
            ),
        ),
    ),
    GroupSpec(
        "chat",
        "Chat khách hàng",
        "Giới hạn lượt hỏi, tốc độ gọi và ngưỡng tin cậy của câu trả lời.",
        (
            FieldSpec(
                "customer_anonymous_turn_limit",
                "Số lượt khách vãng lai trước khi yêu cầu đăng ký",
                "int",
                min=1,
                max=1000,
            ),
            FieldSpec(
                "customer_anonymous_daily_limit", "Lượt hỏi AI mỗi ngày - khách vãng lai", "int", min=1, max=10_000
            ),
            FieldSpec(
                "customer_registered_daily_limit", "Lượt hỏi AI mỗi ngày - khách đã đăng ký", "int", min=1, max=10_000
            ),
            FieldSpec("anonymous_rate_limit_per_window", "Số yêu cầu vãng lai mỗi cửa sổ", "int", min=1, max=10_000),
            FieldSpec("anonymous_rate_limit_window_seconds", "Độ dài cửa sổ giới hạn (giây)", "int", min=1, max=86_400),
            FieldSpec("chat_max_query_chars", "Độ dài câu hỏi tối đa (ký tự)", "int", min=50, max=20_000),
            FieldSpec("chat_latency_budget_seconds", "Ngân sách thời gian trả lời (giây)", "float", min=1, max=60),
            FieldSpec(
                "verifier_threshold_sale",
                "Ngưỡng tin cậy Verifier (Sale)",
                "float",
                "Câu trả lời dưới ngưỡng này bị coi là chưa đủ tin cậy (0 - 1).",
                min=0,
                max=1,
            ),
        ),
    ),
    GroupSpec(
        "inventory",
        "Inventory API",
        "Nguồn tồn kho thời gian thực cho câu hỏi như 'còn căn 2PN nào không?'.",
        (
            FieldSpec("inventory_api_url", "API URL", "text", "Để trống để tắt tra cứu tồn kho."),
            FieldSpec("inventory_api_key", "API key", "secret", "Gửi dạng Bearer token."),
            FieldSpec("inventory_project_map", "Ánh xạ dự án", "textarea", "Dạng 'slug=mã, slug2=mã2, *=mã mặc định'."),
        ),
    ),
)

FIELDS: dict[str, FieldSpec] = {spec.key: spec for group in GROUPS for spec in group.fields}
_GROUP_OF: dict[str, str] = {spec.key: group.id for group in GROUPS for spec in group.fields}

# Settings whose change must rebuild a cached client / breaker, by area.
_LLM_KEYS = {key for key in FIELDS if _GROUP_OF[key] == "llm"}
_GEMINI_CLIENT_KEYS = {"GEMINI_API_KEY"}
_COHERE_KEYS = {"cohere_api_key", "cohere_rerank_timeout_seconds"}
_EMBEDDING_IDENTITY = ("embedding_provider", "embedding_model", "embedding_dimensions")
_EMBEDDING_KEYS = {key for key in FIELDS if key.startswith("embedding_")}
_VECTOR_STORE_KEYS = {*_EMBEDDING_IDENTITY, "qdrant_collection", "hybrid_search_enabled"}


class SettingsValidationError(ValueError):
    """One or more submitted settings are invalid; `errors` maps setting key to a message."""

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("; ".join(f"{key}: {message}" for key, message in errors.items()))
        self.errors = errors


# --------------------------------------------------------------------------------------
# Secrets at rest
# --------------------------------------------------------------------------------------


def _fernet() -> Fernet:
    digest = hashlib.sha256(settings.secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def _decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode("ascii")).decode("utf-8")


def _mask(value: str) -> dict[str, Any]:
    if not value:
        return {"is_set": False, "preview": ""}
    return {"is_set": True, "preview": ("…" + value[-4:]) if len(value) > 8 else "••••"}


# --------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------


def _bounds(spec: FieldSpec) -> tuple[float | None, float | None]:
    return spec.min, spec.max


def _current_values() -> dict[str, Any]:
    return {key: getattr(settings, key) for key in FIELDS}


def _coerce_and_validate(updates: dict[str, Any]) -> dict[str, Any]:
    """Run `updates` through the real `Settings` model so types and constraints match the env path."""
    errors: dict[str, str] = {}
    try:
        candidate = Settings(**{**_current_values(), **updates})
    except ValidationError as exc:
        for error in exc.errors():
            location = error["loc"][0] if error["loc"] else None
            key = location if isinstance(location, str) and location in FIELDS else "_"
            errors.setdefault(key, str(error["msg"]).removeprefix("Value error, "))
        raise SettingsValidationError(errors) from exc
    return {key: getattr(candidate, key) for key in updates}


def _extra_validation(effective: dict[str, Any], updates: dict[str, Any]) -> dict[str, str]:
    """Rules beyond the type: ranges, URLs and names. Only touched keys are checked."""
    errors: dict[str, str] = {}

    for key in updates:
        spec = FIELDS[key]
        value = effective[key]
        if spec.kind in ("int", "float") and not isinstance(value, bool):
            low, high = _bounds(spec)
            if low is not None and value < low:
                errors[key] = f"Giá trị phải từ {low:g} trở lên."
            elif high is not None and value > high:
                errors[key] = f"Giá trị không được vượt quá {high:g}."

    if "llm_provider_order" in updates:
        names = [name.strip().lower() for name in str(effective["llm_provider_order"]).split(",") if name.strip()]
        unknown = [name for name in names if name not in _KNOWN_LLM_PROVIDERS]
        if not names:
            errors["llm_provider_order"] = "Cần ít nhất một provider."
        elif unknown:
            errors["llm_provider_order"] = (
                f"Provider không hợp lệ: {', '.join(unknown)}. Chọn trong openai, gemini, deepseek."
            )

    if "qdrant_collection" in updates and not _COLLECTION_NAME.match(str(effective["qdrant_collection"])):
        errors["qdrant_collection"] = "Chỉ dùng chữ, số, gạch dưới và gạch ngang (tối đa 64 ký tự)."

    for key in ("openai_base_url", "deepseek_base_url", "embedding_base_url", "inventory_api_url"):
        value = str(effective[key]) if key in updates else ""
        if value and not value.startswith(("http://", "https://")):
            errors[key] = "URL phải bắt đầu bằng http:// hoặc https://."

    if "openai_model" in updates and not effective["openai_model"]:
        errors["openai_model"] = "Không được để trống."
    if "embedding_model" in updates and not effective["embedding_model"]:
        errors["embedding_model"] = "Không được để trống."

    return errors


def _vector_store_errors(effective: dict[str, Any], updates: dict[str, Any]) -> dict[str, str]:
    """Refuse embedding / hybrid changes that the target Qdrant collection cannot serve.

    A vector index built by one model silently returns nonsense when queried with another, and
    a size mismatch fails every chat turn. Both are far cheaper to stop here than to diagnose
    from a broken chat afterwards. If Qdrant cannot be reached the check is skipped: the same
    problem is then reported loudly at retrieval time, as before.
    """
    if not _VECTOR_STORE_KEYS.intersection(updates):
        return {}

    from backend.core.qdrant_client import get_qdrant_client
    from backend.services.documents.vector_store_service import DENSE_VECTOR, SPARSE_VECTOR

    collection = str(effective["qdrant_collection"])
    try:
        client = get_qdrant_client()
        if not client.collection_exists(collection):
            return {}
        info = client.get_collection(collection)
    except Exception:
        logger.warning(
            "Could not inspect the Qdrant collection while validating settings; skipping the check.",
            exc_info=True,
            extra={"event": "settings.vector_check.skipped", "collection": collection},
        )
        return {}

    errors: dict[str, str] = {}
    params = info.config.params
    dense = params.vectors.get(DENSE_VECTOR) if isinstance(params.vectors, dict) else None
    points = info.points_count or 0
    old_identity = tuple(getattr(settings, key) for key in _EMBEDDING_IDENTITY)
    new_identity = tuple(effective[key] for key in _EMBEDDING_IDENTITY)

    if dense is not None and dense.size != effective["embedding_dimensions"]:
        errors["embedding_dimensions"] = (
            f"Collection '{collection}' đang có vector {dense.size} chiều, không khớp "
            f"{effective['embedding_dimensions']}. Hãy đặt tên collection mới rồi nạp lại tài liệu."
        )
    elif old_identity != new_identity and points > 0:
        errors["qdrant_collection"] = (
            f"Collection '{collection}' đã có {points} vector tạo bằng embedding hiện tại. Đổi provider/model/số chiều "
            "cần một tên collection mới, sau đó nạp lại tài liệu."
        )

    sparse = params.sparse_vectors
    if effective["hybrid_search_enabled"] and (not sparse or SPARSE_VECTOR not in sparse):
        errors["hybrid_search_enabled"] = (
            f"Collection '{collection}' chưa có vector BM25. Nạp lại tài liệu trước khi bật tìm kiếm lai."
        )
    return errors


# --------------------------------------------------------------------------------------
# Applying a change
# --------------------------------------------------------------------------------------


def _apply(values: dict[str, Any]) -> None:
    with _apply_lock:
        for key, value in values.items():
            setattr(settings, key, value)


def _after_change(keys: set[str], *, embedding_identity_changed: bool) -> None:
    """Drop anything that captured the old values: breakers, API clients, memoised vectors."""
    if keys & _LLM_KEYS:
        from backend.core import llm_router

        llm_router.reset_breakers()
    if keys & _GEMINI_CLIENT_KEYS or "gemini_request_timeout_seconds" in keys:
        from backend.core import gemini_client

        gemini_client._client = None
    if keys & _COHERE_KEYS:
        from backend.core import cohere_client

        cohere_client._client = None
    if keys & _EMBEDDING_KEYS:
        from backend.core import embeddings

        embeddings.clear_query_embedding_cache()
    if embedding_identity_changed:
        # Cached answers were matched with the old model's vectors; they could never hit again.
        from backend.services.chat import cache_service

        cache_service.clear_cache()


def load_overrides(db: Session) -> int:
    """Apply saved overrides to `settings`; returns how many were applied. Never raises."""
    try:
        rows = db.execute(select(AppSetting)).scalars().all()
    except Exception:
        logger.warning("Could not read app_settings; using environment settings.", exc_info=True)
        return 0

    applied = 0
    for row in rows:
        if row.key not in FIELDS:
            logger.warning(
                "Ignoring an unknown saved setting.", extra={"event": "settings.override.unknown", "key": row.key}
            )
            continue
        try:
            value: Any = _decrypt(row.value) if row.is_secret else json.loads(row.value)
            coerced = _coerce_and_validate({row.key: value})
        except (InvalidToken, ValueError, SettingsValidationError):
            logger.warning(
                "Ignoring a saved setting that no longer decrypts or validates.",
                extra={"event": "settings.override.invalid", "key": row.key},
            )
            continue
        _apply(coerced)
        applied += 1

    if applied:
        _after_change(set(FIELDS), embedding_identity_changed=False)
        logger.info("Applied saved settings.", extra={"event": "settings.override.loaded", "count": applied})
    return applied


# --------------------------------------------------------------------------------------
# Reading and writing for the Admin console
# --------------------------------------------------------------------------------------


def get_config(db: Session) -> dict[str, Any]:
    overridden = {row.key for row in db.execute(select(AppSetting)).scalars()}
    groups = []
    for group in GROUPS:
        fields = []
        for spec in group.fields:
            raw = getattr(settings, spec.key)
            fields.append(
                {
                    "key": spec.key,
                    "label": spec.label,
                    "kind": spec.kind,
                    "help": spec.help,
                    "options": list(spec.options),
                    "min": spec.min,
                    "max": spec.max,
                    "placeholder": spec.placeholder,
                    "impact": spec.impact,
                    "source": "db" if spec.key in overridden else "env",
                    "value": _mask(str(raw)) if spec.kind == "secret" else raw,
                }
            )
        groups.append({"id": group.id, "title": group.title, "description": group.description, "fields": fields})
    return {"groups": groups}


def update_config(
    db: Session,
    *,
    values: dict[str, Any],
    clear: list[str],
    reset: list[str],
    username: str,
    user_id: int | None,
) -> list[str]:
    """Validate, persist and apply a change. Returns the keys that actually changed.

    Secrets: a blank value means "keep the stored one" (the browser never has it to resend);
    `clear` blanks it explicitly. `reset` deletes the override so the environment value applies.
    """
    unknown = [key for key in {*values, *clear, *reset} if key not in FIELDS]
    if unknown:
        raise SettingsValidationError({key: "Cấu hình này không được phép chỉnh sửa." for key in unknown})

    not_secret = [key for key in clear if FIELDS[key].kind != "secret"]
    if not_secret:
        raise SettingsValidationError({key: "Chỉ khóa bí mật mới có thể xóa." for key in not_secret})

    submitted: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, str) and not key.endswith("_prefix"):
            value = value.strip()  # pasted keys and URLs often carry a trailing newline or space
        if FIELDS[key].kind == "secret" and (value is None or value == ""):
            continue
        submitted[key] = value
    for key in clear:
        submitted[key] = ""

    if reset:
        env_defaults = Settings()
        for key in reset:
            submitted[key] = getattr(env_defaults, key)

    if not submitted and not reset:
        return []

    coerced = _coerce_and_validate(submitted)
    changed = {key: value for key, value in coerced.items() if value != getattr(settings, key) or key in reset}
    if not changed:
        return []

    effective = {**_current_values(), **changed}
    errors = {**_extra_validation(effective, changed), **_vector_store_errors(effective, changed)}
    if errors:
        raise SettingsValidationError(errors)

    identity_changed = any(effective[key] != getattr(settings, key) for key in _EMBEDDING_IDENTITY)

    for key, value in changed.items():
        existing = db.get(AppSetting, key)
        if key in reset:
            if existing is not None:
                db.delete(existing)
            continue
        is_secret = FIELDS[key].kind == "secret"
        stored = _encrypt(str(value)) if is_secret else json.dumps(value)
        if existing is None:
            db.add(AppSetting(key=key, value=stored, is_secret=is_secret, updated_by=username))
        else:
            existing.value = stored
            existing.is_secret = is_secret
            existing.updated_by = username
    db.commit()

    _apply(changed)
    _after_change(set(changed), embedding_identity_changed=identity_changed)

    log_event(
        "settings.updated",
        user_id=user_id,
        username=username,
        changed=sorted(changed),
        cleared=sorted(set(clear) & set(changed)),
        reset=sorted(set(reset) & set(changed)),
    )
    return sorted(changed)
