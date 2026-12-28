"""The forms of an audit. No form has a value of the file."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Status(StrEnum):
    reading = "reading"
    mapping = "mapping"
    running = "running"
    done = "done"
    failed = "failed"


BAD_FILE = "We cannot read this file. Send a CSV file or an Excel file (.xlsx) without a password."
FAULTS = {
    "empty": "The file has no rows with contacts.",
    "no_header": "The first row must have the names of the columns.",
    "too_many_rows": "The file has more than 5,000 rows. Send a part of the list.",
    "too_many_columns": "The file has more than 100 columns.",
    "too_large": "The file is too large.",
    "several_tables": "The workbook has more than one sheet with data. Keep one sheet.",
    "sensitive": (
        "The file has a column with sensitive data, for example a passport, card or health column."
        " Remove that column and send the file again."
    ),
    "internal_error": "The audit stopped because of a fault. Send the file again.",
}


class ColumnOut(BaseModel):
    position: int
    header: str
    fill_rate: float
    suggested: str | None
    choices: list[str]


class ColumnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: Annotated[int, Field(ge=0, le=1000)]
    key: Annotated[str, StringConstraints(max_length=48)]


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: Annotated[list[ColumnIn], Field(max_length=100)]
    # The country of the rows that do not have one.
    country: Annotated[str, StringConstraints(max_length=100)] | None = None


class Emails(BaseModel):
    given: int = 0
    missing: int = 0
    bad_form: int = 0
    filler: int = 0
    duplicates: int = 0
    role: int = 0
    free: int = 0
    disposable: int = 0
    # Only for the rows of open markets.
    no_mail_server: int = 0
    server_unknown: int = 0


class Phones(BaseModel):
    given: int = 0
    bad_form: int = 0
    # A spreadsheet changed the number to a form such as 9.19E+11, so digits are lost.
    damaged: int = 0


class Share(BaseModel):
    """Percent of the full list, with the range for a confidence of 95%."""

    percent: float
    low: float
    high: float


class Estimate(BaseModel):
    deliverable: Share
    risky: Share
    undeliverable: Share
    unknown: Share


class Sample(BaseModel):
    # The different addresses that we can check, and the ones that we checked.
    population: int
    asked: int
    answered: int
    estimate: Estimate | None
    reason: str | None


class SmallCount(BaseModel):
    """A count from 1 to 4 is not in the report, because it can say something about one person."""

    count: int | None
    under_five: bool


class Replacements(BaseModel):
    compared: int
    companies: SmallCount
    replaceable: SmallCount


class Report(BaseModel):
    rows: int
    unreadable_rows: int
    # The rows of closed or unknown markets. They have only the simple checks.
    closed_rows: int
    emails: Emails
    phones: Phones
    sample: Sample
    # None if the list has less than 50 rows to compare.
    replacements: Replacements | None


class AuditCreated(BaseModel):
    id: uuid.UUID


class AuditItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: Status
    created_at: datetime
    expires_at: datetime


class AuditOut(AuditItem):
    progress: int
    error: str | None
    message: str | None
    columns: list[ColumnOut]
    report: Report | None
