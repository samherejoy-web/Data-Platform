"""The brand_versions table and the request and response bodies."""

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints
from sqlalchemy import DateTime, FetchedValue
from sqlalchemy.orm import Mapped, mapped_column

from prooflead.db import Base, Version

ASSET_KEY = re.compile(r"[0-9a-f]{64}\.(png|jpg|webp|svg)")
_COLOR = re.compile(r"#[0-9a-f]{6}")
_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
# The last label starts with a letter, so an IP address does not match.
_HOST = re.compile(rf"({_LABEL}\.)+[a-z]([a-z0-9-]{{0,61}}[a-z0-9])")
_MAILBOX = re.compile(r"[A-Za-z0-9._%+-]{1,64}")
# Visible ASCII without the characters that can end an HTML attribute or confuse a browser.
_URL = re.compile(r"[!#-;=?-\[\]-_a-~]+")
_LINE_OR_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


class Brand(Base):
    __tablename__ = "brand_versions"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads it

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    status: Mapped[str]
    version: Mapped[int]
    product_name: Mapped[str]
    logo_dark_key: Mapped[str | None]
    logo_light_key: Mapped[str | None]
    favicon_key: Mapped[str | None]
    accent: Mapped[str]
    accent_ink: Mapped[str]
    support_email: Mapped[str | None]
    sender_name: Mapped[str | None]
    sender_email: Mapped[str | None]
    terms_url: Mapped[str | None]
    privacy_url: Mapped[str | None]
    custom_domain: Mapped[str | None]
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def _one_line(value: str) -> str:
    value.encode()  # Fails on a lone surrogate.
    if _LINE_OR_CONTROL.search(value) or not value.strip():
        raise ValueError("empty text, line break or control character")
    return value.strip()


def _matches(pattern: re.Pattern[str], value: str) -> str:
    if not pattern.fullmatch(value):
        raise ValueError("wrong form")
    return value


def _color(value: str) -> str:
    return _matches(_COLOR, value.lower())


def _host(value: str) -> str:
    return _matches(_HOST, value.lower())


def _email(value: str) -> str:
    mailbox, _, host = value.partition("@")
    return f"{_matches(_MAILBOX, mailbox)}@{_host(host)}"


def _https_url(value: str) -> str:
    parts = urlsplit(_matches(_URL, value))
    if parts.scheme != "https" or "@" in parts.netloc:
        raise ValueError("not a plain https address")
    _host(parts.hostname or "")
    _ = parts.port  # Fails on a bad port.
    return value


def _asset_key(value: str) -> str:
    return _matches(ASSET_KEY, value)


Name = Annotated[str, StringConstraints(max_length=80), AfterValidator(_one_line)]
Color = Annotated[str, AfterValidator(_color)]
Host = Annotated[str, StringConstraints(max_length=253), AfterValidator(_host)]
Email = Annotated[str, StringConstraints(max_length=254), AfterValidator(_email)]
HttpsUrl = Annotated[str, StringConstraints(max_length=500), AfterValidator(_https_url)]
AssetKey = Annotated[str, AfterValidator(_asset_key)]


class PublicBrand(BaseModel):
    """What a visitor can see."""

    model_config = ConfigDict(from_attributes=True)

    product_name: Name
    logo_dark_key: AssetKey | None
    logo_light_key: AssetKey | None
    favicon_key: AssetKey | None
    accent: Color
    accent_ink: Color
    support_email: Email | None
    terms_url: HttpsUrl | None
    privacy_url: HttpsUrl | None


class BrandValues(PublicBrand):
    """What staff can change. No value has a default, so a page cannot clear one by accident."""

    sender_name: Name | None
    sender_email: Email | None
    custom_domain: Host | None


class DraftSave(BrandValues):
    version: Version | None  # The version of the draft on the page. Null makes a new draft.


class DraftPublish(BaseModel):
    version: Version


class BrandOut(BrandValues):
    id: uuid.UUID
    status: Literal["draft", "published", "archived"]
    version: int
    published_at: datetime | None


class BrandOverview(BaseModel):
    published: BrandOut
    draft: BrandOut | None
    archived: list[BrandOut]  # The newest first.


class AssetOut(BaseModel):
    key: str
    content_type: str
