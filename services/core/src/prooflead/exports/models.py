"""The request and response bodies of the exports."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from prooflead.credits.models import Key
from prooflead.delivery.models import FieldKey
from prooflead.fields.models import Entity
from prooflead.rates.models import Count
from prooflead.search.filters import Group
from prooflead.search.service import Sort

EXPORT_LIMIT = 25_000


class Format(StrEnum):
    csv = "csv"
    xlsx = "xlsx"
    json = "json"


class ExportPriceIn(BaseModel):
    """Give `ids`, or `filters` with `count`. Then the export has the first results."""

    model_config = ConfigDict(extra="forbid")

    entity: Entity
    ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=EXPORT_LIMIT)
    filters: Group | None = None
    sort: list[Sort] = Field(default=[], max_length=3)
    count: Annotated[int, Field(strict=True, ge=1, le=EXPORT_LIMIT)] | None = None
    columns: list[FieldKey] = Field(min_length=1, max_length=100)
    # Also take an email with the status Unknown, or of a domain that accepts each address.
    allow_unknown: bool = False

    @model_validator(mode="after")
    def need_one_source(self) -> Self:
        if (self.ids is None) == (self.filters is None):
            raise ValueError("give ids or filters")
        if (self.count is None) != (self.filters is None):
            raise ValueError("filters need a count, and ids have none")
        return self


class ExportIn(ExportPriceIn):
    key: Key
    format: Format
    # The price that the person confirmed. A higher price needs a new confirmation.
    max_credits: Count


class ExportPrice(BaseModel):
    # The records that the search has now, up to the count of the request.
    records: int
    # The price if each record is new and complete. The real price is not higher.
    max_credits: int
    available: int


class ExportStatus(StrEnum):
    running = "running"
    # Some email servers asked for a later check.
    waiting = "waiting"
    finishing = "finishing"
    complete = "complete"
    cancelled = "cancelled"
    stopped = "stopped"


class ExportOut(BaseModel):
    id: uuid.UUID
    user_id: str
    entity: Entity
    format: Format
    status: ExportStatus
    fault: str | None
    total: int
    delivered: int
    # Records that are not in the file, with the number for each reason.
    left_out: dict[str, int]
    charged: int
    max_credits: int
    created_at: datetime
    wake_at: datetime | None
    finished_at: datetime | None
    # Null: there is no file, or its time is over.
    file_until: datetime | None


class ReceiptRow(BaseModel):
    position: int
    record_id: uuid.UUID
    state: str
    credits: int
    # The SHA-256 of the values that the account got.
    content_hash: str | None
