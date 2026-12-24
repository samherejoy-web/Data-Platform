"""The saved_views table and the request and response bodies."""

import json
import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, JsonValue, StringConstraints
from sqlalchemy import DateTime, FetchedValue, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from prooflead.db import Base, Version


class SavedView(Base):
    __tablename__ = "saved_views"
    # Read the values that the database sets as part of the INSERT and UPDATE.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads it

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    account_id: Mapped[str]
    owner_id: Mapped[str]
    name: Mapped[str]
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB)
    columns: Mapped[list[str]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(server_default=FetchedValue())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue(), onupdate=func.now()
    )


def _storable[T](value: T) -> T:
    """PostgreSQL cannot store NaN, infinity, a zero character or a lone surrogate."""
    encoded = json.dumps(value, allow_nan=False, ensure_ascii=False)
    encoded.encode()  # Fails on a lone surrogate.
    if "\\u0000" in encoded.replace("\\\\", ""):
        raise ValueError("zero character")
    return value


Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
    AfterValidator(_storable),
]
Filters = Annotated[dict[str, JsonValue], AfterValidator(_storable)]
Columns = Annotated[list[str], AfterValidator(_storable)]


class ViewCreate(BaseModel):
    name: Name
    filters: Filters
    columns: Columns


class ViewUpdate(BaseModel):
    """A value that is missing or null does not change."""

    version: Version
    name: Name | None = None
    filters: Filters | None = None
    columns: Columns | None = None


class ViewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: str
    name: str
    filters: dict[str, JsonValue]
    columns: list[str]
    version: int
    created_at: datetime
    updated_at: datetime
