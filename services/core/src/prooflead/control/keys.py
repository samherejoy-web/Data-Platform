"""The keyed hashes that a suppression entry can name.

An entry and a record must give the same hash for the same value. So all code gets them here.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from prooflead.crypto import ContactCipher
from prooflead.imports.normalise import (
    canonical_linkedin,
    email_address,
    own_domain,
    parse_phone,
    phone_parts,
)


class Kind(StrEnum):
    email = "email"
    phone = "phone"
    linkedin = "linkedin"
    domain = "domain"


GLOBAL_KINDS = frozenset({Kind.email, Kind.phone, Kind.linkedin})
ACCOUNT_KINDS = frozenset({Kind.email, Kind.phone, Kind.domain})
# A phone number of a file without a country has only its digits. This hash finds them.
_DIGITS = "phone_digits"
# These match keys of the import have the same hash as an entry.
MATCH_KINDS = frozenset(map(str, (Kind.email, Kind.linkedin, Kind.domain)))

_Text = Annotated[str, StringConstraints(max_length=500)]


class Key(BaseModel):
    """A value in clear text. It never goes to the database, a log or an audit row."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    kind: Kind
    value: _Text
    # For a phone number without a country code: the name or the code of the country.
    country: Annotated[str, StringConstraints(max_length=100)] | None = None

    def __repr__(self) -> str:
        return f"Key(kind={self.kind!r})"

    __str__ = __repr__


@dataclass(frozen=True)
class Hashed:
    kind: Kind
    digest: bytes
    # The other forms of a phone number.
    others: tuple[bytes, ...] = ()


@dataclass
class HashedKeys:
    good: list[Hashed] = field(default_factory=list)
    # The places of the values that are not correct, from 0.
    refused: list[int] = field(default_factory=list)


def _hash(cipher: ContactCipher, key: Key) -> Hashed | None:
    value: str | None = None
    others: tuple[bytes, ...] = ()
    if key.kind == Kind.email:
        value = email_address(key.value)
    elif key.kind == Kind.phone:
        phone = parse_phone(key.value, key.country)
        value = phone.e164 if phone else None
        if value:
            code, national = phone_parts(value)
            forms = (national, code + national)
            others = tuple(cipher.digest(_DIGITS, form.lstrip("0")) for form in forms)
    elif key.kind == Kind.linkedin:
        found = canonical_linkedin(key.value)
        value = found[1] if found and found[0] == "person" else None
    else:
        value = own_domain(key.value)
    if value is None:
        return None
    return Hashed(key.kind, cipher.digest(key.kind, value), others)


def hash_keys(cipher: ContactCipher, keys: Sequence[Key], allowed: Iterable[Kind]) -> HashedKeys:
    """100,000 phone numbers need some seconds, so run a large list in a thread."""
    kinds = frozenset(allowed)
    result = HashedKeys()
    for number, key in enumerate(keys):
        found = _hash(cipher, key) if key.kind in kinds else None
        if found is None:
            result.refused.append(number)
        else:
            result.good.append(found)
    return result


def record_hashes(cipher: ContactCipher, contacts: Iterable[str]) -> set[bytes]:
    """The hashes of the email addresses and phone numbers of a record, as the import stores them.

    The domain of an address has a hash too, because an account can hide a full domain.
    """
    found = set()
    for value in contacts:
        text = value.lower()
        if "@" in text:
            found.add(cipher.digest(Kind.email, text))
            found.add(cipher.digest(Kind.domain, text.rpartition("@")[2]))
        else:
            found.add(cipher.digest(Kind.phone, text))
            if not text.startswith("+"):
                found.add(cipher.digest(_DIGITS, text.lstrip("0")))
    return found
