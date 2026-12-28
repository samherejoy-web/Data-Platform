"""The mark of a global centre.

A global centre is a company in India with a company above it in a different country. A group that
sells IT or staff services also has such units. They get their own mark, so a customer can hide
them. The two marks come from our data only, and an unknown country gives no mark.
"""

import re
import uuid
from collections.abc import Iterable, Mapping, Set
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.imports.countries import country_code

HOME = "IN"
IN_HOUSE = "in_house"
SERVICE = "service_company"
_SERVICE = re.compile(
    r"\bit services\b|\binformation technology (and|&) services\b|\bit consulting\b"
    r"|\boutsourc|\bstaffing\b|\bbpo\b|\bbusiness process\b|\bmanaged services\b",
    re.IGNORECASE,
)
_FIELDS = ("industry", "industry_group", "sub_industry")


def _value(row: Mapping[str, Any], key: str) -> str:
    return str(row.get(key) or (row.get("attributes") or {}).get(key) or "")


def _is_service(row: Mapping[str, Any]) -> bool:
    return any(_SERVICE.search(_value(row, key)) for key in _FIELDS)


def _abroad(row: Mapping[str, Any]) -> bool:
    code = country_code(_value(row, "company_country"))
    return code is not None and code != HOME


def mark(company: Mapping[str, Any], above: Iterable[Mapping[str, Any]]) -> str | None:
    """`above` are the companies above, in any order."""
    above = list(above)
    if country_code(_value(company, "company_country")) != HOME:
        return None
    if not any(_abroad(row) for row in above):
        return None
    return SERVICE if any(_is_service(row) for row in (company, *above)) else IN_HOUSE


async def marks(
    session: AsyncSession,
    companies: Mapping[uuid.UUID, Mapping[str, Any]],
    trees: Mapping[uuid.UUID, Set[str]],
) -> dict[uuid.UUID, str]:
    """`trees` has the IDs of the companies above each company."""
    wanted = {one for key in companies for one in trees.get(key, ())}
    if not wanted:
        return {}
    rows = await session.execute(
        text("SELECT * FROM core.companies WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"ids": list(wanted)},
    )
    found = {str(row["id"]): dict(row) for row in rows.mappings()}
    result = {}
    for key, company in companies.items():
        above = [found[one] for one in trees.get(key, ()) if one in found]
        if kind := mark(company, above):
            result[key] = kind
    return result
