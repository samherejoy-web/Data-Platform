"""Measures the search with many synthetic records. pytest does not collect it by default.

Run it when the computer has no other work:
SPEED_PEOPLE=200000 pytest tests/speed_search.py -s
"""

import asyncio
import os
import random
import statistics
import time

from conftest import DatabaseUrls, run_as
from test_filters import rule
from test_index import Index
from test_search import COLUMNS, Api, api, index, kit

__all__ = ["api", "index", "kit"]

PEOPLE = int(os.environ.get("SPEED_PEOPLE", "50000"))
SEARCHES = 200
TARGET_MS = 800
CITIES = ["Pune", "Mumbai", "Chennai", "Kochi", "Delhi", "Austin", "Boston", "Denver"]
TITLES = ["CTO", "CEO", "Director of Sales", "Data Engineer", "HR Manager", "VP Marketing"]
INDUSTRIES = ["Software", "Banking", "Retail", "Healthcare", "Logistics"]


def _pick(values: list[str], number: str) -> str:
    listed = ", ".join(f"'{value}'" for value in values)
    return f"(ARRAY[{listed}])[1 + (hashtext(({number})::text) & 1048575) % {len(values)}]"


def _record_rows() -> tuple[str, ...]:
    companies = max(PEOPLE // 10, 1)
    company_id = "md5('company' || {0})::uuid"
    return (
        "INSERT INTO core.companies (id, company_name, domain, industry, employee_count,"  # noqa: S608
        f" company_city) SELECT {company_id.format('n')}, 'Company ' || n,"
        f" 'company' || n || '.example', {_pick(INDUSTRIES, 'n')}, 1 + n * 7919 % 20000,"
        f" {_pick(CITIES, 'n')} FROM generate_series(1, {companies}) n",
        "INSERT INTO core.people (id, company_id, first_name, last_name, full_name, title,"  # noqa: S608
        " seniority_rank, city, country)"
        f" SELECT md5('person' || n)::uuid, {company_id.format(f'(1 + n % {companies})')},"
        " 'First' || n % 5000, 'Last' || n, 'First' || n % 5000 || ' Last' || n,"
        f" {_pick(TITLES, 'n')}, 1 + n % 9, {_pick(CITIES, 'n * 31')}, 'India'"
        f" FROM generate_series(1, {PEOPLE}) n",
        *(
            # The check refuses a record without a source.
            "INSERT INTO core.record_sources (record_id, batch_id, entity, priority, fields, keys,"  # noqa: S608
            f" hashes) SELECT id, id, '{entity}', 1, '{{}}', '[]', '{{}}' FROM core.{table}"
            for entity, table in (("company", "companies"), ("person", "people"))
        ),
    )


def _body(chance: random.Random) -> dict[str, object]:
    low = chance.randrange(1, 10000)
    choices = [
        rule("city", "is", *chance.sample(CITIES, 2)),
        rule("title", "contains", chance.choice(["director", "engineer", "manager", "cto"])),
        rule("industry", "is", chance.choice(INDUSTRIES)),
        rule("employee_count", "between", str(low), str(low + 5000)),
        rule("city", "is", chance.choice(CITIES), exclude=True),
    ]
    page = chance.choice([1, 1, 1, 2, 20])
    filters = {"all": chance.sample(choices, chance.randint(1, 3))}
    return {"filters": filters, "columns": COLUMNS, "size": 50, "page": page}


async def test_the_search_is_fast(index: Index, api: Api, database_urls: DatabaseUrls) -> None:
    start = time.monotonic()
    # The triggers of the queue stay off, because the rebuild reads all records.
    await run_as(
        database_urls.superuser,
        "SET session_replication_role = replica",
        *_record_rows(),
        "ANALYZE core.people",
        "ANALYZE core.companies",
    )
    loaded = time.monotonic()
    await index.rebuild()
    ready = time.monotonic()

    chance = random.Random(7)  # noqa: S311 - the same searches in each run
    times: list[float] = []

    async def one(body: dict[str, object]) -> None:
        begin = time.monotonic()
        await api.rows(body)
        times.append((time.monotonic() - begin) * 1000)

    assert (await api.rows({}))["total"] == min(PEOPLE, 10_000)
    bodies = [_body(chance) for _ in range(SEARCHES)]
    for body in bodies:
        await one(body)
    alone = sorted(times)
    times.clear()
    for first in range(0, SEARCHES, 5):
        await asyncio.gather(*(one(body) for body in bodies[first : first + 5]))
    together = sorted(times)

    print(f"\n{PEOPLE} people: load {loaded - start:.0f} s, index {ready - loaded:.0f} s")
    for name, found in (("1 at a time", alone), ("5 at a time", together)):
        p95 = found[int(len(found) * 0.95)]
        print(f"{name}: median {statistics.median(found):.0f} ms, p95 {p95:.0f} ms")
    assert alone[int(SEARCHES * 0.95)] < TARGET_MS
