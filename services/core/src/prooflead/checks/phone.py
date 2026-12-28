"""The possible line type of a phone number. No free tool can tell if a number is active."""

from enum import StrEnum

from prooflead.imports.normalise import parse_phone


class LineType(StrEnum):
    """The words that a customer sees. The import stores the same words."""

    mobile = "mobile"
    fixed_line = "fixed line"
    # The usual result for a number in the US.
    fixed_line_or_mobile = "fixed line or mobile"
    toll_free = "toll free"
    premium_rate = "premium rate"
    shared_cost = "shared cost"
    voip = "voip"
    personal_number = "personal number"
    pager = "pager"
    company_number = "company number"
    voicemail = "voicemail"
    unknown = "unknown"


def line_type(number: str) -> LineType:
    """`number` is in the E.164 form. A number without a country gives `unknown`."""
    phone = parse_phone(number, None)
    return LineType((phone and phone.line_type) or LineType.unknown)
