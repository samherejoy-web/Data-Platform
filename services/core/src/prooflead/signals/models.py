"""The kinds and the values of a signal. A provider sends free text, so each value has a limit."""

from datetime import date
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

LIST_SIZE = 50


class SignalKind(StrEnum):
    hiring = "hiring"
    funding = "funding"
    leadership_change = "leadership_change"
    expansion = "expansion"
    acquisition = "acquisition"
    layoff = "layoff"
    new_location = "new_location"
    product_launch = "product_launch"
    partnership = "partnership"
    ipo = "ipo"


def plain_text(value: str) -> str:
    """One line without control characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())


Text = Annotated[str, Field(max_length=200), AfterValidator(plain_text)]
Texts = Annotated[list[Text], Field(max_length=LIST_SIZE)]


class Detail(BaseModel):
    """`open_jobs` and the lists belong to `hiring`. The others belong to `funding`."""

    model_config = ConfigDict(extra="ignore")

    open_jobs: Annotated[int, Field(ge=0, le=1_000_000)] | None = None
    titles: Texts = []
    locations: Texts = []
    departments: Texts = []
    stage: Text | None = None
    amount: Annotated[int, Field(ge=0, le=10**15)] | None = None
    currency: Annotated[str, Field(pattern="^[A-Z]{3}$")] | None = None


class Signal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: Annotated[str, Field(max_length=500)]
    """The domain or the website of the company."""
    kind: SignalKind
    on: date
    detail: Detail = Detail()
