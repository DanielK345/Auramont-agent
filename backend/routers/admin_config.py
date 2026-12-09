from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.deps import require_role
from backend.core.enums import UserRole
from backend.core.mysql_client import get_db
from backend.models.user import User
from backend.services import runtime_settings_service as config_service

router = APIRouter(prefix="/admin/config", tags=["Admin Config"])


class ConfigField(BaseModel):
    key: str
    label: str
    kind: str
    help: str
    options: list[str]
    min: float | None
    max: float | None
    placeholder: str
    impact: str
    source: str
    # A plain value, or {"is_set", "preview"} for a secret - the key itself never leaves the server.
    value: Any


class ConfigGroup(BaseModel):
    id: str
    title: str
    description: str
    fields: list[ConfigField]


class ConfigResponse(BaseModel):
    groups: list[ConfigGroup]


class ConfigUpdateRequest(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    # Secret keys to blank out explicitly (a blank value in `values` means "keep the stored key").
    clear: list[str] = Field(default_factory=list)
    # Keys whose saved override is deleted so the environment value applies again.
    reset: list[str] = Field(default_factory=list)


class ConfigUpdateResponse(BaseModel):
    changed: list[str]
    config: ConfigResponse


@router.get("", response_model=ConfigResponse)
def get_config(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(UserRole.ADMIN)),
) -> ConfigResponse:
    return ConfigResponse(**config_service.get_config(db))


@router.put("", response_model=ConfigUpdateResponse)
def update_config(
    payload: ConfigUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(UserRole.ADMIN)),
) -> ConfigUpdateResponse:
    """Save admin overrides; they apply to the running process immediately and survive restarts."""
    try:
        changed = config_service.update_config(
            db,
            values=payload.values,
            clear=payload.clear,
            reset=payload.reset,
            username=user.username,
            user_id=user.id,
        )
    except config_service.SettingsValidationError as exc:
        db.rollback()
        labels = {key: config_service.FIELDS[key].label for key in exc.errors if key in config_service.FIELDS}
        detail = "; ".join(f"{labels.get(key, 'Cấu hình')}: {message}" for key, message in exc.errors.items())
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail) from exc

    return ConfigUpdateResponse(changed=changed, config=ConfigResponse(**config_service.get_config(db)))
