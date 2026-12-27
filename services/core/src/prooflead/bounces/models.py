"""The words, the messages and the bodies of the bounce reports."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict

from prooflead.fields.models import Reason


class FileKind(StrEnum):
    """The kinds of files. `eml` is one message of a mail server."""

    csv = "csv"
    tsv = "tsv"
    txt = "txt"
    xlsx = "xlsx"
    eml = "eml"


class State(StrEnum):
    # The worker did not decide yet.
    new = "new"
    accepted = "accepted"
    refused = "refused"
    waiting = "waiting"


class Hold(StrEnum):
    """Why staff must look at a report."""

    new_account = "new_account"
    many_bounces = "many_bounces"


class Why(StrEnum):
    returned = "returned"
    # The line is not a hard bounce.
    soft_bounce = "soft_bounce"
    mailbox_full = "mailbox_full"
    blocked = "blocked"
    other_code = "other_code"
    no_code = "no_code"
    not_a_bounce = "not_a_bounce"
    bad_address = "bad_address"
    bad_line = "bad_line"
    duplicate = "duplicate"
    # The hard bounce gives no credit.
    not_delivered = "not_delivered"
    company_address = "company_address"
    too_old = "too_old"
    no_charge = "no_charge"
    already_returned = "already_returned"
    staff_refused = "staff_refused"
    # The report waits.
    new_account = "new_account"
    many_bounces = "many_bounces"


MESSAGES = {
    Why.returned: "The credits are back in your balance.",
    Why.soft_bounce: "This is a temporary fault. The address can work later.",
    Why.mailbox_full: "The mailbox exists, but it is full.",
    Why.blocked: "The receiver blocked your message because of its rules or your sender domain. The"
    " address can be good. Read the sender requirements: https://support.google.com/a/answer/81126",
    Why.other_code: "This code does not say that the mailbox or the domain is missing."
    " Only codes such as 5.1.1 and 5.1.10 say this.",
    Why.no_code: "This line has no status code such as 5.1.1.",
    Why.not_a_bounce: "This event is not a bounce.",
    Why.bad_address: "This line has no email address.",
    Why.bad_line: "We cannot read this line.",
    Why.duplicate: "This address is in an earlier line.",
    Why.not_delivered: "This account did not get this address from us.",
    Why.company_address: "This is the general address of a company. It has no price of its own.",
    Why.too_old: "The delivery was more than 14 days before the report.",
    Why.no_charge: "The delivery of this address was free.",
    Why.already_returned: "The credits for this record came back before.",
    Why.staff_refused: "Our staff looked at this report and refused it.",
    Why.new_account: "This account is less than 7 days old, so our staff look at the report.",
    Why.many_bounces: "More than 25 percent of the addresses of the last 30 days bounced, so our"
    " staff look at the report.",
}  # fmt: skip

FAULTS = {
    "empty": "The file is empty.",
    "no_address_column": "The file has no column with the name Email or Recipient.",
    "no_code_column": "The file has no column with the name Code, Status or Reason.",
    "no_bounce": "The message has no delivery status.",
    "too_many_lines": "The file has too many lines. Send smaller files.",
    "too_large": "The content of the file is too large. Send smaller files.",
    "internal_error": "Something went wrong. Send the same file again to continue.",
    "no_space": "Something went wrong. Send the same file again to continue.",
}
BAD_FILE = "We cannot read this file."


class ReportCreated(BaseModel):
    id: uuid.UUID


class ReasonCount(BaseModel):
    reason: Why
    message: str
    count: int


class StateOut(BaseModel):
    count: int = 0
    reasons: list[ReasonCount] = []


class LineOut(BaseModel):
    line: int
    state: State
    reason: Why


class ReportOut(BaseModel):
    id: uuid.UUID
    status: Literal["processing", "done", "failed"]
    # Only for a report that failed.
    error: str | None
    message: str | None
    created_at: datetime
    finished_at: datetime | None
    # The credits that came back.
    credits: int
    accepted: StateOut
    refused: StateOut
    waiting: StateOut
    # The lines that are not accepted. `next_after` gives the next page.
    lines: list[LineOut]
    next_after: int | None


class WaitingReport(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    account_id: str
    user_id: str
    created_at: datetime
    hold: Hold
    waiting: int
    # The credits that an approval gives.
    credits: int


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    reason: Reason
