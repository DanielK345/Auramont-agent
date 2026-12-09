from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.mysql_client import Base
from backend.utils.time import utcnow


class AppSetting(Base):
    """One admin-edited override of an environment setting.

    `key` is the `Settings` attribute name. The value is JSON text, except for secrets
    (`is_secret`), where it is a Fernet token so an API key is never readable from a
    database dump. A row exists only for settings an admin changed; everything else keeps
    coming from the environment.
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
