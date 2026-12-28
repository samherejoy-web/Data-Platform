"""Finds the ISO code of a country from its name or code in a file."""

import re

from phonenumbers import SUPPORTED_REGIONS

# One line for each country: ISO code, then the names that files use.
_NAMES = """
AE united arab emirates; uae
AR argentina
AT austria
AU australia
BD bangladesh
BE belgium
BG bulgaria
BH bahrain
BR brazil; brasil
CA canada
CH switzerland
CL chile
CN china; peoples republic of china; prc
CO colombia
CZ czech republic; czechia
DE germany; deutschland
DK denmark
EG egypt
ES spain; espana
FI finland
FR france
GB united kingdom; uk; great britain; england; scotland; wales; northern ireland
GR greece
HK hong kong
HU hungary
ID indonesia
IE ireland; republic of ireland
IL israel
IN india; ind; bharat; republic of india
IT italy; italia
JP japan
KE kenya
KR south korea; republic of korea; korea republic of
KW kuwait
LK sri lanka
LU luxembourg
MX mexico
MY malaysia
NG nigeria
NL netherlands; the netherlands; holland
NO norway
NP nepal
NZ new zealand
OM oman
PE peru
PH philippines; the philippines
PK pakistan
PL poland
PT portugal
QA qatar
RO romania
RU russia; russian federation
SA saudi arabia; ksa; kingdom of saudi arabia
SE sweden
SG singapore
TH thailand
TR turkey; turkiye
TW taiwan
UA ukraine
US united states; united states of america; usa; america; the united states
VN vietnam; viet nam
ZA south africa
"""
_CODES = {
    name.strip(): line[:2] for line in _NAMES.strip().splitlines() for name in line[3:].split(";")
}
_MARKS = re.compile(r"[.,'()]")


def country_code(text: str | None) -> str | None:
    """None means an unknown country. The function never guesses from a part of a text."""
    if not text or len(text) > 60:
        return None
    name = " ".join(_MARKS.sub("", text).lower().split())
    code = name.upper()
    if code in SUPPORTED_REGIONS:
        return code
    return _CODES.get(name)


def country_names() -> dict[str, str]:
    """The ISO code for each name that files use."""
    return dict(_CODES)


def names_of(code: str) -> list[str]:
    """The names and the code of a country, because a record keeps the text of its source."""
    return [*(name for name, found in _CODES.items() if found == code), code]
