"""The market gates: which countries we sell, to which plan, and which buyers we refuse.

The market of a person has all countries that the record shows. All of them must be open. So a
closed country always wins, and a change of a gate needs no change of a record or of the index.
"""

import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import phonenumbers
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.control.models import (
    FieldClass,
    Gates,
    GatesIn,
    GateVersion,
    Signals,
)
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext
from prooflead.errors import ApiError
from prooflead.imports.countries import country_code
from prooflead.plans.service import active_catalog, active_plan

# No gate can open this market.
UNKNOWN = "unknown"
_JOIN = "+"
_CONTACTS = (FieldClass.email, FieldClass.phone)
# The countries of the sources that did not win. The load writes this. It is not a field.
OTHER_COUNTRIES = "other_countries"
_LOCK = text("SELECT pg_advisory_xact_lock(hashtext('gate_versions'))")
_BILLING = text("SELECT country FROM core.billing_accounts WHERE account_id = :account")
_COMPANIES = text(
    "SELECT id, company_country, attributes FROM core.companies"
    " WHERE id = ANY(CAST(:ids AS uuid[]))"
)
_PERSON = text("SELECT * FROM core.people WHERE id = :id AND status = 'active'")


# The market of a record


def _country(row: Mapping[str, Any] | None, key: str) -> str | None:
    """None if the record has no country. A text that we cannot read gives UNKNOWN."""
    if row is None:
        return None
    # A field can have the storage "column" and still have its values in the attributes.
    value = str(row.get(key) or (row.get("attributes") or {}).get(key) or "").strip()
    return (country_code(value) or UNKNOWN) if value else None


def _phone_country(number: str) -> str | None:
    """None for a number without a country code, because it says nothing."""
    if not number.startswith("+"):
        return None
    try:
        parsed = phonenumbers.parse(number)
    except phonenumbers.NumberParseException:
        return UNKNOWN
    region = phonenumbers.region_code_for_number(parsed)
    if region is None:
        # A country code of only one country is sufficient.
        regions = phonenumbers.region_codes_for_country_code(parsed.country_code or 0)
        region = regions[0] if len(regions) == 1 else None
    # A number that belongs to no country has the region 001.
    return region if region in phonenumbers.SUPPORTED_REGIONS else UNKNOWN


def signals(
    person: Mapping[str, Any], company: Mapping[str, Any] | None, phones: Iterable[str]
) -> Signals:
    """All that the record says about its country."""
    country = _country(person, "country")
    company_country = _country(company, "company_country")
    numbers = sorted({code for one in phones if (code := _phone_country(one))})
    others = (person.get("attributes") or {}).get(OTHER_COUNTRIES) or person.get(OTHER_COUNTRIES)
    # A company has staff in many countries. So its country counts only if there is no better one.
    found = {one for one in (country or company_country, *numbers, *(others or ())) if one}
    return Signals(
        market=_JOIN.join(sorted(found)) or UNKNOWN,
        country=country,
        company_country=company_country,
        phone_countries=numbers,
    )


def market_of(
    record: Mapping[str, Any], company: Mapping[str, Any] | None, phones: Iterable[str]
) -> str:
    """The market of a person. If the signals differ, it has all of them, for example DE+IN."""
    return signals(record, company, phones).market


def codes(market: str) -> list[str]:
    return market.split(_JOIN)


def _phones(cipher: ContactCipher, person: Mapping[str, Any]) -> list[str]:
    opened = json.loads(cipher.open(person["contacts"])) if person["contacts"] else {}
    return [str(value) for value in opened.values() if value and "@" not in str(value)]


async def _signals_of(
    session: AsyncSession, cipher: ContactCipher, people: Mapping[uuid.UUID, Mapping[str, Any]]
) -> dict[uuid.UUID, Signals]:
    wanted = {row["company_id"] for row in people.values() if row["company_id"]}
    companies: dict[uuid.UUID, Mapping[str, Any]] = {}
    if wanted:
        rows = await session.execute(_COMPANIES, {"ids": list(wanted)})
        companies = {row["id"]: dict(row) for row in rows.mappings()}
    return {
        key: signals(row, companies.get(row["company_id"]), _phones(cipher, row))
        for key, row in people.items()
    }


async def markets_of(
    session: AsyncSession, cipher: ContactCipher, people: Mapping[uuid.UUID, Mapping[str, Any]]
) -> dict[uuid.UUID, str]:
    """The market of each person. The session needs staff rights."""
    found = await _signals_of(session, cipher, people)
    return {key: one.market for key, one in found.items()}


# The gates


def open_countries(gates: Gates, plan: str, field_class: FieldClass) -> set[str]:
    """The countries that this plan can get. For `all`, the emails and the phones must be open."""
    if field_class == FieldClass.all:
        return set.intersection(*(open_countries(gates, plan, one) for one in _CONTACTS))
    return {
        gate.country
        for gate in gates.open
        if gate.field_class in (FieldClass.all, field_class)
        and (gate.plans is None or plan in gate.plans)
    }


def gate_open(gates: Gates, plan: str, country: str, field_class: FieldClass) -> bool:
    """`country` is a code, or a market with more than one. Then all of them must be open."""
    return set(codes(country)) <= open_countries(gates, plan, field_class)


def open_classes(gates: Gates, plan: str, market: str) -> set[FieldClass]:
    """The contact values that can go out. If it is empty, the person cannot go out."""
    return {one for one in _CONTACTS if gate_open(gates, plan, market, one)}


def open_sets(gates: Gates, plan: str) -> list[list[str]]:
    """The open countries of each class, without repeats. The search finds a person if one of
    them has all countries of the person. This is the same rule as `open_classes`."""
    found = {tuple(sorted(open_countries(gates, plan, one))) for one in _CONTACTS}
    return [list(one) for one in sorted(found) if one]


async def active_version(session: AsyncSession) -> GateVersion:
    """The gates of now. Without them there is an error, so that no record goes out."""
    version = await session.scalar(select(GateVersion).order_by(GateVersion.id.desc()).limit(1))
    if version is None:
        raise LookupError("the market gates are not there")
    return version


async def active(session: AsyncSession) -> Gates:
    return Gates.model_validate((await active_version(session)).gates)


async def for_account(session: AsyncSession, account: str) -> tuple[Gates, str]:
    """The gates of now and the plan of the account. The session needs staff rights.

    It refuses an account whose billing country is in the list of refused countries.
    """
    gates = await active(session)
    if await session.scalar(_BILLING, {"account": account}) in gates.refused_buyers:
        raise refused_buyer()
    return gates, (await active_plan(session, account)).key


def refused_buyer() -> ApiError:
    return ApiError(403, "country_refused", "We cannot sell data to your billing country.")


async def need_country(session: AsyncSession, account: str) -> None:
    """Stops an account without a billing country before its first contact value.

    Without the country, nobody knows if we can sell to this account.
    """
    if await session.scalar(_BILLING, {"account": account}) is None:
        raise ApiError(
            409,
            "country_missing",
            "First, the owner must select the billing country on the Billing page.",
        )


def without_closed(
    cipher: ContactCipher, person: Mapping[str, Any], classes: set[FieldClass]
) -> Mapping[str, Any]:
    """The person without the contact values of the closed classes.

    The facts about a value also go away, for example the line type of a phone.
    """
    if classes == set(_CONTACTS) or not person["contacts"]:
        return person
    values = json.loads(cipher.open(person["contacts"]))
    kept = {
        key: value
        for key, value in values.items()
        if (FieldClass.email if "@" in str(value) else FieldClass.phone) in classes
    }
    facts = tuple(f"{key}_" for key in values.keys() - kept.keys())
    left = {key: None if key.startswith(facts) else value for key, value in person.items()}
    left["attributes"] = {
        key: value
        for key, value in (person.get("attributes") or {}).items()
        if not key.startswith(facts)
    }
    return left | {"contacts": cipher.seal(json.dumps(kept)) if kept else None}


# The work of the staff


async def list_versions(
    session: AsyncSession, before: int | None, limit: int
) -> Sequence[GateVersion]:
    """The newest version is first. It is the active one."""
    query = select(GateVersion).order_by(GateVersion.id.desc()).limit(limit)
    if before is not None:
        query = query.where(GateVersion.id < before)
    return (await session.scalars(query)).all()


async def change(session: AsyncSession, ctx: AccessContext, body: GatesIn) -> GateVersion:
    """Adds a version. It works at the next request."""
    # Two changes at the same time must see each other.
    await session.execute(_LOCK)
    before = await active_version(session)
    if before.id != body.version:
        raise ApiError(409, "gates_changed", "Somebody changed the gates. Read them again.")
    known = {plan.key for plan in (await active_catalog(session)).plans}
    faults = {
        f"gates.open.{number}.plans": "This plan does not exist."
        for number, gate in enumerate(body.gates.open)
        if gate.plans and not known.issuperset(gate.plans)
    }
    if faults:
        raise ApiError(422, "invalid_request", "The request is not valid.", faults)
    version = GateVersion(
        gates=body.gates.model_dump(mode="json"), created_by=ctx.user_id, reason=body.reason
    )
    session.add(version)
    await session.flush()
    await record(
        session,
        ctx,
        "gates.change",
        f"gate_version:{version.id}",
        before.gates,
        version.gates,
        body.reason,
    )
    return version


async def signals_for_staff(
    session: AsyncSession, cipher: ContactCipher, person: uuid.UUID
) -> tuple[Signals, list[str]]:
    """Why a person is open or closed, and the plans that can get the person."""
    row = (await session.execute(_PERSON, {"id": person})).mappings().one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "This person does not exist.")
    found = (await _signals_of(session, cipher, {person: dict(row)}))[person]
    gates = await active(session)
    plans = [plan.key for plan in (await active_catalog(session)).plans]
    return found, [plan for plan in plans if open_classes(gates, plan, found.market)]
