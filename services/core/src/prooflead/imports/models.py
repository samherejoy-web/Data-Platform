"""The import_batches table and the request and response bodies."""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import DateTime, FetchedValue, LargeBinary
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from prooflead.db import Base, Version
from prooflead.fields.models import Reason, clean_text
from prooflead.imports.mapping import MapItem

# The web proxy permits a body of 2 MB.
PART_BYTES = 1_500_000
MAX_FILE_BYTES = 5 * 1024**3


class Status(StrEnum):
    uploading = "uploading"
    profiling = "profiling"
    mapping = "mapping"
    dry_run = "dry_run"
    ready = "ready"
    running = "running"
    done = "done"
    failed = "failed"
    undoing = "undoing"
    undone = "undone"


class SourceClass(StrEnum):
    manual_research = "manual_research"
    public_business_source = "public_business_source"
    licensed_partner = "licensed_partner"
    not_classified = "not_classified"


class Batch(Base):
    __tablename__ = "import_batches"
    # Read the values that the database sets as part of the INSERT and UPDATE.
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads it

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    upload_id: Mapped[uuid.UUID]
    filename: Mapped[str]
    size_bytes: Mapped[int]
    table_name: Mapped[str | None]
    source_name: Mapped[str]
    source_class: Mapped[str]
    source_date: Mapped[date | None]
    priority: Mapped[int]
    status: Mapped[str] = mapped_column(server_default=FetchedValue())
    columns: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=FetchedValue())
    examples: Mapped[bytes | None] = mapped_column(LargeBinary)
    mapping: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=FetchedValue())
    mapping_version: Mapped[int] = mapped_column(server_default=FetchedValue())
    dry_version: Mapped[int | None]
    dry_counts: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    counts: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    checkpoint: Mapped[int] = mapped_column(server_default=FetchedValue())
    error_code: Mapped[str | None]
    version: Mapped[int] = mapped_column(server_default=FetchedValue())
    created_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def _file_name(value: str) -> str:
    # A browser can send a full path. Only the last part is useful.
    name = clean_text(value.replace("\\", "/").rpartition("/")[2])
    if not name:
        raise ValueError("a file name is necessary")
    return name


class BatchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: Annotated[str, StringConstraints(max_length=255), AfterValidator(_file_name)]
    size_bytes: int = Field(ge=1, le=MAX_FILE_BYTES)
    source_name: Annotated[
        str, AfterValidator(clean_text), StringConstraints(min_length=1, max_length=80)
    ]
    source_class: SourceClass = SourceClass.not_classified
    source_date: date | None = None
    priority: int = Field(default=50, ge=0, le=100)


class MappingSave(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Version
    mapping: list[MapItem] = Field(max_length=1000)


class BatchStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Version


class BatchUndo(BatchStep):
    reason: Reason


class BatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    size_bytes: int
    table_name: str | None
    source_name: str
    source_class: SourceClass
    source_date: date | None
    priority: int
    status: Status
    dry_counts: dict[str, int] | None
    counts: dict[str, int] | None
    error_code: str | None
    version: int
    created_by: str
    created_at: datetime
    finished_at: datetime | None


class BatchCreated(BatchOut):
    part_bytes: int = PART_BYTES


class ColumnOut(BaseModel):
    position: int
    header: str
    fill_rate: float
    distinct: int
    examples: list[str]
    suggested: str | None
    score: int
    choices: list[str]


class FieldOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str
    entity: str
    type: str


class BatchDetail(BatchOut):
    columns: list[ColumnOut]
    # The fields that a column can fill. The list is empty before the server read the file.
    fields: list[FieldOut]
    mapping: list[MapItem]
    # The place, for example "column 3", and the problem.
    problems: dict[str, str]
    dry_run_current: bool


class RejectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    row_number: int
    kind: str
    reason: str
