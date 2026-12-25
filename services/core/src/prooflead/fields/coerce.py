"""Makes a raw value, for example from a file, into the type of a field."""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit

from prooflead.fields.models import FieldType, clean_text

# The range of the PostgreSQL bigint type.
_MAX_INTEGER = 2**63 - 1
_MAX_NUMBER_LENGTH = 40
# A comma is accepted only between groups of three digits, or in the Indian form:
# groups of two digits and then one group of three, for example 12,00,000.
_DIGITS = r"[+-]?(\d{1,3}(,\d{3})+|\d{1,2}(,\d{2})+,\d{3}|\d+)"
_INTEGER = re.compile(_DIGITS, re.ASCII)
_DECIMAL = re.compile(_DIGITS + r"(\.\d+)?", re.ASCII)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_OTHER_DATE = re.compile(r"\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}", re.ASCII)
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_PHONE = re.compile(r"\+?[0-9 ().-]+")
_BOOLEANS = {"yes": True, "true": True, "1": True, "no": False, "false": False, "0": False}


@dataclass(frozen=True)
class CoerceResult:
    """A value of None with no error means that there is no value."""

    value: object = None
    # The message never repeats the raw value, which can be personal data.
    error: str | None = None


class _Invalid(Exception):
    pass


def _text(raw: object) -> str:
    # Python refuses to write a very long integer as text.
    if isinstance(raw, int) and raw.bit_length() > 1000:
        raise _Invalid("This number is too large.")
    if isinstance(raw, bool) or not isinstance(raw, str | int):
        raise _Invalid("This value is not text.")
    return clean_text(str(raw))


def _number_text(raw: object, pattern: re.Pattern[str]) -> str:
    if isinstance(raw, float) and math.isfinite(raw):
        # repr gives the short form. Decimal keeps it free of exponents here.
        raw = format(Decimal(repr(raw)), "f").removesuffix(".0")
    text = _text(raw)
    if len(text) > _MAX_NUMBER_LENGTH or not pattern.fullmatch(text):
        raise _Invalid("This value is not a valid number.")
    return text.replace(",", "")


def _integer(raw: object) -> int:
    value = int(_number_text(raw, _INTEGER))
    if not -_MAX_INTEGER - 1 <= value <= _MAX_INTEGER:
        raise _Invalid("This number is too large.")
    return value


def _decimal(raw: object) -> Decimal:
    return Decimal(_number_text(raw, _DECIMAL))


def _boolean(raw: object) -> bool:
    text = str(raw) if isinstance(raw, bool) else _text(raw)
    value = _BOOLEANS.get(text.lower())
    if value is None:
        raise _Invalid("Write yes or no.")
    return value


def _date(raw: object) -> date:
    # A datetime is a date too, but it has a time that would be lost.
    if type(raw) is date:
        return raw
    text = _text(raw)
    if _ISO_DATE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise _Invalid("This date does not exist.") from None
    if _OTHER_DATE.fullmatch(text):
        raise _Invalid("This date is ambiguous. Write it as YYYY-MM-DD.")
    raise _Invalid("This value is not a date. Write it as YYYY-MM-DD.")


def _url(raw: object) -> str:
    text = _text(raw)
    try:
        parts = urlsplit(text)
        _ = parts.port  # Fails on a port that is not a number.
    except ValueError:
        raise _Invalid("This value is not a web address.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname or re.search(r"\s", text):
        raise _Invalid("Write a web address that starts with http:// or https://.")
    return text


def _keyword_list(raw: object) -> list[str] | None:
    items = raw if isinstance(raw, list | tuple) else re.split("[;,]", _text(raw))
    # A dict keeps the first of each item, in order.
    values = dict.fromkeys(_text(item) for item in items)
    values.pop("", None)
    return list(values) or None


def _email(raw: object) -> str:
    text = _text(raw)
    if not _EMAIL.fullmatch(text):
        raise _Invalid("This value is not an email address.")
    return text


def _phone(raw: object) -> str:
    text = _text(raw)
    digits = sum(char.isdigit() for char in text)
    if not _PHONE.fullmatch(text) or not 4 <= digits <= 15:
        raise _Invalid("This value is not a phone number.")
    return text


_READERS: dict[FieldType, Callable[[object], object]] = {
    FieldType.text: _text,
    FieldType.keyword: _text,
    FieldType.keyword_list: _keyword_list,
    FieldType.integer: _integer,
    FieldType.decimal: _decimal,
    FieldType.boolean: _boolean,
    FieldType.date: _date,
    FieldType.url: _url,
    FieldType.email: _email,
    FieldType.phone: _phone,
}


def coerce_value(field_type: FieldType, raw: object) -> CoerceResult:
    if raw is None or (isinstance(raw, str) and not clean_text(raw)):
        return CoerceResult()
    try:
        return CoerceResult(_READERS[field_type](raw))
    except _Invalid as error:
        return CoerceResult(error=str(error))
