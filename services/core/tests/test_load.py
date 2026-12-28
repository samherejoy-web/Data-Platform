"""Load, merge and undo against the real database. Storage is in memory."""

import asyncio
import json
import random
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from conftest import DatabaseUrls, clear_records, run_as
from sqlalchemy import text

from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.fields.seed import seed
from prooflead.imports import load
from prooflead.imports.load import Counts, run_batch, undo_batch
from prooflead.imports.models import PART_BYTES
from prooflead.imports.service import part_key
from prooflead.jobs import WORKER

HEADERS = {
    "Full name": "full_name",
    "Title": "title",
    "City": "city",
    "Country": "country",
    "Email": "primary_email",
    "Second email": "secondary_email",
    "LinkedIn": "person_linkedin_url",
    "Skills": "skills",
    "Company": "company_name",
    "Domain": "domain",
    "Company country": "company_country",
    "Company LinkedIn": "company_linkedin_url",
    "CIN": "cin",
    "Employees": "employee_count",
    "Legal name": "legal_name",
    "Email status": "primary_email_status",
    "Mobile": "mobile_phone",
    "Mobile DND": "mobile_phone_do_not_call",
    "Work phone": "work_phone",
}
BY_KEY = {key: header for header, key in HEADERS.items()}
ASHA = {
    "full_name": "Asha Rao",
    "title": "Sales Manager",
    "city": "Pune",
    "country": "India",
    "primary_email": "asha.rao@acme.example",
    "company_name": "Acme Pvt Ltd",
    "domain": "acme.example",
    "company_country": "India",
}
PROFILE = "https://www.linkedin.com/in/"


class Memory:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def put(self, key: str, data: bytes) -> None:
        self.files[key] = data

    async def get(self, key: str) -> bytes | None:
        return self.files.get(key)

    async def exists(self, key: str) -> bool:
        return key in self.files


@dataclass
class Kit:
    """An import without the API: `add` makes a batch that is ready to run."""

    database: Database
    urls: DatabaseUrls
    cipher: ContactCipher = field(
        default_factory=lambda: ContactCipher({1: bytes(range(32))}, bytes(32))
    )
    storage: Memory = field(default_factory=Memory)

    async def add(self, *rows: dict[str, str], date: str | None = None, priority: int = 50) -> Any:
        def cell(value: str) -> str:
            return '"' + value.replace('"', '""') + '"'

        lines = [",".join(HEADERS)]
        lines += [",".join(cell(row.get(key, "")) for key in HEADERS.values()) for row in rows]
        return await self.add_file("\n".join(lines).encode(), date, priority)

    async def add_file(self, data: bytes, date: str | None = None, priority: int = 50) -> Any:
        batch = uuid.uuid4()
        for number, start in enumerate(range(0, len(data), PART_BYTES), start=1):
            await self.storage.put(part_key(batch, number), data[start : start + PART_BYTES])
        mapping = [
            {"position": number, "action": "map", "key": key}
            for number, key in enumerate(HEADERS.values())
        ]
        columns = [{"position": n, "header": name} for n, name in enumerate(HEADERS)]
        async with self.database.session(WORKER) as session:
            await session.execute(
                text(
                    "INSERT INTO core.import_batches (id, upload_id, filename, size_bytes,"
                    " source_name, source_class, source_date, priority, status, columns, mapping,"
                    " mapping_version, created_by) VALUES (:id, :id, 'people.csv', :size, 'Test',"
                    " 'not_classified', CAST(CAST(:date AS text) AS date), :priority, 'running',"
                    " CAST(:columns AS jsonb), CAST(:mapping AS jsonb), 1, 'staff-1')"
                ),
                {
                    "id": batch,
                    "size": len(data),
                    "date": date,
                    "priority": priority,
                    "columns": json.dumps(columns),
                    "mapping": json.dumps(mapping),
                },
            )
        return batch

    async def run(self, batch: Any, *, dry: bool = False, chunk: int = 1000) -> Counts:
        if dry:
            await self.set_status(batch, "dry_run")
        counts = await run_batch(
            self.database, self.storage, self.cipher, batch, dry=dry, chunk=chunk
        )
        assert counts.read == (
            counts.created + counts.merged + counts.rejected + counts.quarantined
        ), counts
        return counts

    async def load(self, *rows: dict[str, str], **options: Any) -> Any:
        batch = await self.add(*rows, **options)
        await self.run(batch)
        return batch

    async def set_status(self, batch: Any, status: str) -> None:
        await run_as(
            self.urls.superuser,
            f"UPDATE core.import_batches SET status = '{status}' WHERE id = '{batch}'",  # noqa: S608
        )

    async def undo(self, batch: Any) -> None:
        await self.set_status(batch, "undoing")
        await undo_batch(self.database, self.cipher, batch)

    async def all(self, query: str) -> list[Any]:
        async with self.database.session(WORKER) as session:
            return list((await session.execute(text(query))).mappings())

    async def people(self) -> list[dict[str, Any]]:
        """The active people with their contact values and attributes in one dict."""
        rows = await self.all(
            "SELECT p.*, c.company_name, c.domain FROM core.people p"
            " LEFT JOIN core.companies c ON c.id = p.company_id"
            " WHERE p.status = 'active' ORDER BY p.full_name, p.city"
        )
        return [self._open(row) for row in rows]

    async def companies(self) -> list[dict[str, Any]]:
        rows = await self.all(
            "SELECT * FROM core.companies WHERE status = 'active' ORDER BY company_name"
        )
        return [self._open(row) for row in rows]

    def _open(self, row: Any) -> dict[str, Any]:
        contacts = json.loads(self.cipher.open(row["contacts"])) if row["contacts"] else {}
        return dict(row) | row["attributes"] | contacts

    async def pairs(self) -> int:
        return len(await self.all("SELECT id FROM core.review_pairs"))


@pytest.fixture
async def kit(database_urls: DatabaseUrls) -> AsyncIterator[Kit]:
    await run_as(
        database_urls.superuser,
        "DELETE FROM core.record_sources",
        "TRUNCATE core.record_merges, core.review_pairs, core.import_rejects,"
        " core.import_batches, core.jobs",
    )
    await clear_records(database_urls)
    await seed(database_urls.owner)
    database = Database(database_urls.app)
    yield Kit(database, database_urls)
    await database.dispose()


async def test_a_row_makes_a_person_and_a_company(kit: Kit) -> None:
    batch = await kit.add(ASHA)

    assert await kit.run(batch) == Counts(read=1, created=1)

    [person] = await kit.people()
    assert person["full_name"] == "Asha Rao"
    assert person["primary_email"] == "asha.rao@acme.example"
    assert person["seniority_rank"] == 6
    assert person["import_batch"] == str(batch)
    assert person["source_name"] == "Test"
    assert (person["company_name"], person["domain"]) == ("Acme Pvt Ltd", "acme.example")
    [row] = await kit.all("SELECT status, counts FROM core.import_batches")
    assert row["status"] == "done"
    assert row["counts"]["created"] == 1


# The match table of spec section 4.3.
@pytest.mark.parametrize(
    ("first", "second", "people", "pairs"),
    [
        (ASHA, ASHA | {"city": "Mumbai", "primary_email": "ASHA.RAO@acme.example "}, 1, 0),
        (
            ASHA | {"person_linkedin_url": f"{PROFILE}asha-rao/"},
            {
                "full_name": "A. Rao",
                "company_name": "Other",
                "person_linkedin_url": "http://in.linkedin.com/in/Asha-Rao?trk=x",
            },
            1,
            0,
        ),
        (ASHA, ASHA | {"primary_email": "", "company_name": "ACME Private Limited"}, 1, 0),
        (ASHA, ASHA | {"primary_email": "", "city": "Mumbai"}, 2, 1),
        (ASHA, ASHA | {"primary_email": "", "full_name": "Ravi Rao"}, 2, 0),
    ],
    ids=["email", "linkedin", "name-company-city", "different-city", "different-name"],
)
async def test_the_match_table(
    kit: Kit, first: dict[str, str], second: dict[str, str], people: int, pairs: int
) -> None:
    await kit.load(first)
    await kit.load(second)

    assert len(await kit.people()) == people
    assert await kit.pairs() == pairs


async def test_a_role_address_does_not_merge_people(kit: Kit) -> None:
    await kit.load(ASHA | {"primary_email": "info@acme.example"})
    await kit.load(ASHA | {"primary_email": "info@acme.example", "full_name": "Ravi Shah"})

    assert len(await kit.people()) == 2


async def test_two_keys_that_point_to_two_records_merge_them(kit: Kit) -> None:
    await kit.load(ASHA | {"city": "Pune"})
    await kit.load({"full_name": "A Rao", "person_linkedin_url": f"{PROFILE}asha"})
    assert len(await kit.people()) == 2

    await kit.load(ASHA | {"person_linkedin_url": f"{PROFILE}asha"})

    [person] = await kit.people()
    assert person["primary_email"] == "asha.rao@acme.example"
    assert person["person_linkedin_url"]


async def test_a_strong_key_that_disagrees_makes_a_review_pair(kit: Kit) -> None:
    await kit.load(ASHA | {"person_linkedin_url": f"{PROFILE}asha-one"})
    await kit.load({"full_name": "Asha R", "person_linkedin_url": f"{PROFILE}asha-two"})

    # This row has the email of the first person and the profile of the second person.
    await kit.load(ASHA | {"person_linkedin_url": f"{PROFILE}asha-two"})

    assert len(await kit.people()) == 2
    assert await kit.pairs() == 1


@pytest.mark.parametrize(
    "same",
    [
        {"cin": "U72200KA2015PTC082988"},
        {"domain": "acme.example"},
        {"company_linkedin_url": "https://www.linkedin.com/company/acme/"},
        {"company_name": "Acme Private Limited", "company_country": "India"},
    ],
    ids=["cin", "domain", "linkedin", "name-country"],
)
async def test_companies_match_in_each_way(kit: Kit, same: dict[str, str]) -> None:
    await kit.load({"company_name": "Acme Pvt Ltd", "company_country": "India"} | same)
    await kit.load({"company_name": "Acme India"} | same)

    assert len(await kit.companies()) == 1


async def test_companies_with_one_name_in_two_countries_stay_separate(kit: Kit) -> None:
    await kit.load({"company_name": "Acme", "company_country": "India"})
    await kit.load({"company_name": "Acme", "company_country": "United States"})

    assert len(await kit.companies()) == 2


async def test_the_newest_source_wins_then_the_priority_then_the_length(kit: Kit) -> None:
    async def titles(*steps: tuple[str, str | None, int]) -> str:
        await clear_records(kit.urls)
        await run_as(kit.urls.superuser, "DELETE FROM core.record_sources")
        for title, date, priority in steps:
            await kit.load(ASHA | {"title": title}, date=date, priority=priority)
        [person] = await kit.people()
        return str(person["title"])

    new, old = "2026-05-01", "2024-05-01"
    assert await titles(("Director", new, 10), ("Sales Manager", old, 90)) == "Director"
    assert await titles(("Director", new, 90), ("Sales Manager", new, 10)) == "Director"
    assert await titles(("Director", new, 50), ("Sales Manager", new, 50)) == "Sales Manager"
    assert await titles(("Director", old, 50), ("Sales Manager", None, 90)) == "Director"


async def test_the_seniority_comes_from_the_title_that_wins(kit: Kit) -> None:
    await kit.load(ASHA | {"title": "CEO"}, date="2024-01-01")
    await kit.load(ASHA | {"title": "Sales Manager"}, date="2026-01-01")

    [person] = await kit.people()
    assert (person["title"], person["seniority_rank"]) == ("Sales Manager", 6)


async def test_an_empty_value_does_not_remove_a_value_and_lists_join(kit: Kit) -> None:
    await kit.load(ASHA | {"skills": "Sales; CRM"}, date="2024-01-01")
    await kit.load(ASHA | {"skills": "CRM; Excel", "city": ""}, date="2026-01-01")

    [person] = await kit.people()
    assert person["city"] == "Pune"
    assert sorted(person["skills"]) == ["CRM", "Excel", "Sales"]


async def test_a_second_import_of_one_file_creates_nothing(kit: Kit) -> None:
    rows = [ASHA | {"full_name": f"Person {n}", "primary_email": f"p{n}@a.example"} for n in "abc"]
    await kit.load(*rows)

    counts = await kit.run(await kit.add(*rows))

    assert (counts.created, counts.merged) == (0, 3)


def many(count: int) -> list[dict[str, str]]:
    """Rows of different people. One of ten repeats an earlier email, and some are not usable."""
    chance = random.Random(7)  # noqa: S311 - test data
    rows: list[dict[str, str]] = []
    for n in range(count):
        if n % 10 == 9:
            rows.append(chance.choice(rows))
        elif n % 100 == 50:
            rows.append({"city": "Pune"})
        else:
            company = n % 97
            rows.append(
                {
                    "full_name": f"Person{n} Family{n}",
                    "title": "Sales Manager",
                    "city": "Pune",
                    "country": "India",
                    "primary_email": f"person{n}@company{company}.example",
                    "company_name": f"Company{company}",
                    "domain": f"company{company}.example",
                }
            )
    return rows


async def test_the_counts_reconcile_for_many_rows(kit: Kit) -> None:
    rows = many(5000)
    batch = await kit.add(*rows)

    counts = await kit.run(batch)

    different = {row["primary_email"] for row in rows if "primary_email" in row}
    assert counts.read == 5000
    assert counts.created == len(different) == len(await kit.people())
    assert counts.rejected == sum("primary_email" not in row for row in rows)
    rejects = await kit.all("SELECT DISTINCT kind, reason FROM core.import_rejects")
    assert [dict(row) for row in rejects] == [{"kind": "rejected", "reason": "no_identity"}]


async def test_a_bad_line_goes_to_quarantine_and_the_next_line_is_good(kit: Kit) -> None:
    good = ",".join(ASHA.get(key, "") for key in HEADERS.values())
    lines = [",".join(HEADERS), good + ",one,two", good]

    counts = await kit.run(await kit.add_file("\n".join(lines).encode()))

    assert counts == Counts(read=2, created=1, quarantined=1)


@pytest.mark.parametrize("dry", [True, False])
async def test_the_counts_show_the_people_without_a_market(kit: Kit, dry: bool) -> None:
    """The gates refuse a person without a country, so the staff must know it before the import."""
    nowhere = {"country": "", "company_country": ""}
    batch = await kit.add(
        ASHA,
        ASHA | nowhere | {"primary_email": "no.country@acme.example"},
        ASHA | nowhere | {"primary_email": "bad@acme.example", "country": "Atlantis"},
        ASHA | {"primary_email": "company@acme.example", "country": ""},
        ASHA | nowhere | {"primary_email": "phone@acme.example", "mobile_phone": "+919812345678"},
        {"company_name": "Only A Company", "domain": "only.example"},
    )

    counts = await kit.run(batch, dry=dry)

    assert counts.read == 6
    assert counts.no_market == 2


async def test_a_dry_run_reads_10000_rows_and_writes_no_record(kit: Kit) -> None:
    batch = await kit.add(*many(10_500))

    counts = await kit.run(batch, dry=True)

    assert counts.read == 10_000
    assert counts.created > 8000
    assert await kit.people() == await kit.companies() == []
    for table in ("record_keys", "record_sources", "import_rejects"):
        assert await kit.all(f"SELECT 1 FROM core.{table}") == []  # noqa: S608 - a fixed name
    [row] = await kit.all("SELECT status, dry_counts, checkpoint FROM core.import_batches")
    assert (row["status"], row["checkpoint"]) == ("ready", 0)
    assert row["dry_counts"]["read"] == 10_000


async def test_a_stop_in_the_middle_does_not_repeat_or_lose_rows(
    kit: Kit, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = many(500)
    batch = await kit.add(*rows)
    real, calls = load.write_chunk, 0

    async def stops(*args: Any, **options: Any) -> Any:
        nonlocal calls
        calls += 1
        result = await real(*args, **options)
        if calls == 3:
            raise ConnectionError  # After the writes, and before the commit.
        return result

    monkeypatch.setattr(load, "write_chunk", stops)
    with pytest.raises(ConnectionError):
        await kit.run(batch, chunk=100)
    assert (await kit.all("SELECT checkpoint FROM core.import_batches"))[0]["checkpoint"] == 200
    monkeypatch.undo()

    counts = await kit.run(batch, chunk=100)

    assert counts.read == 500
    different = {row["primary_email"] for row in rows if "primary_email" in row}
    assert counts.created == len(different) == len(await kit.people())


async def test_a_batch_that_ended_does_not_run_again(kit: Kit) -> None:
    batch = await kit.load(ASHA)

    assert await kit.run(batch) == Counts(read=1, created=1)
    assert len(await kit.people()) == 1


async def test_two_batches_at_one_time_make_one_record(kit: Kit) -> None:
    rows = many(300)
    first, second = await kit.add(*rows), await kit.add(*reversed(rows))

    counts = await asyncio.gather(kit.run(first, chunk=20), kit.run(second, chunk=20))

    different = {row["primary_email"] for row in rows if "primary_email" in row}
    assert sum(count.created for count in counts) == len(different) == len(await kit.people())
    assert len(await kit.companies()) == len({row["domain"] for row in rows if "domain" in row})


async def test_an_undo_removes_the_records_of_the_batch(kit: Kit) -> None:
    batch = await kit.load(*many(300))

    await kit.undo(batch)

    for table in ("people", "companies", "record_keys", "record_sources", "record_merges"):
        assert await kit.all(f"SELECT 1 FROM core.{table}") == []  # noqa: S608 - a fixed name
    assert (await kit.all("SELECT status FROM core.import_batches"))[0]["status"] == "undone"


async def test_an_undo_keeps_the_values_of_a_later_batch(kit: Kit) -> None:
    first = await kit.load(ASHA | {"title": "CEO", "employee_count": "50"}, date="2024-01-01")
    await kit.load(ASHA | {"title": "Sales Manager", "skills": "CRM"}, date="2026-01-01")

    await kit.undo(first)

    [person] = await kit.people()
    assert (person["title"], person["skills"]) == ("Sales Manager", ["CRM"])
    [company] = await kit.companies()
    assert company["employee_count"] is None
    # The keys of the second batch still find the person.
    assert (await kit.run(await kit.add(ASHA))).merged == 1


async def test_an_undo_brings_back_the_older_value(kit: Kit) -> None:
    await kit.load(ASHA | {"title": "CEO"}, date="2024-01-01")
    second = await kit.load(ASHA | {"title": "Sales Manager"}, date="2026-01-01")

    await kit.undo(second)

    [person] = await kit.people()
    assert (person["title"], person["seniority_rank"]) == ("CEO", 2)


async def test_an_undo_separates_two_records_that_the_batch_merged(kit: Kit) -> None:
    await kit.load(ASHA)
    await kit.load({"full_name": "A Rao", "person_linkedin_url": f"{PROFILE}asha"})
    bridge = await kit.load(ASHA | {"person_linkedin_url": f"{PROFILE}asha"})
    assert len(await kit.people()) == 1

    await kit.undo(bridge)

    people = await kit.people()
    assert [person["full_name"] for person in people] == ["A Rao", "Asha Rao"]
    assert people[1]["person_linkedin_url"] is None


async def test_contact_values_are_not_readable_in_the_tables(kit: Kit) -> None:
    await kit.load(ASHA)

    for table in ("people", "companies", "record_keys", "record_sources", "import_batches"):
        rows = await kit.all(f"SELECT t::text AS row FROM core.{table} t")  # noqa: S608
        content = str(rows).lower()
        assert "asha.rao" not in content
        assert b"asha.rao".hex() not in content


@pytest.fixture(params=["encoding", "missing"])
def broken(request: pytest.FixtureRequest) -> Callable[[Kit, Any], None]:
    def change(kit: Kit, batch: Any) -> None:
        if request.param == "missing":
            kit.storage.files.clear()
        else:
            kit.storage.files[part_key(batch, 1)] = b"\x00\x01" * 50

    return change


async def test_a_file_that_is_not_readable_fails_the_batch(
    kit: Kit, broken: Callable[[Kit, Any], None]
) -> None:
    batch = await kit.add(ASHA)
    broken(kit, batch)

    await run_batch(kit.database, kit.storage, kit.cipher, batch, dry=False)

    [row] = await kit.all("SELECT status, error_code FROM core.import_batches")
    assert row["status"] == "failed"
    assert row["error_code"]


# The findings of the first review.

MOBILE = "+1 201 555 0123"


async def test_an_archived_contact_field_stays_encrypted(kit: Kit) -> None:
    await kit.load(ASHA | {"mobile_phone": MOBILE})
    await run_as(
        kit.urls.superuser,
        "UPDATE core.field_defs SET status = 'archived', archived_at = now()"
        " WHERE key = 'mobile_phone'",
    )

    await kit.load(ASHA | {"title": "Chief Sales Officer"})

    for table in ("people", "record_sources"):
        rows = await kit.all(f"SELECT t::text AS row FROM core.{table} t")  # noqa: S608
        assert "2015550123" not in str(rows)


@pytest.mark.parametrize("together", [True, False], ids=["one-batch", "two-batches"])
async def test_do_not_call_stays_with_the_number(kit: Kit, together: bool) -> None:
    asked = ASHA | {"mobile_phone": MOBILE, "mobile_phone_do_not_call": "yes"}
    if together:
        await kit.load(asked, asked | {"mobile_phone_do_not_call": "no"})
    else:
        await kit.load(asked, date="2024-01-01")
        await kit.load(ASHA | {"mobile_phone": MOBILE}, date="2026-01-01")

    [person] = await kit.people()
    assert person["mobile_phone_do_not_call"] is True

    # A different number does not have the flag of the old one.
    await kit.load(ASHA | {"mobile_phone": "+1 201 555 0188"}, date="2026-02-01")
    [person] = await kit.people()
    assert person.get("mobile_phone_do_not_call") is None


async def test_a_dry_run_that_runs_again_does_not_change_a_real_import(kit: Kit) -> None:
    batch = await kit.add(ASHA)

    await run_batch(kit.database, kit.storage, kit.cipher, batch, dry=True)

    [row] = await kit.all("SELECT status, dry_counts FROM core.import_batches")
    assert (row["status"], row["dry_counts"]) == ("running", None)


async def test_an_undo_of_a_merge_moves_the_later_values_back(kit: Kit) -> None:
    await kit.load(ASHA)
    await kit.load({"full_name": "A Rao", "person_linkedin_url": f"{PROFILE}asha"})
    bridge = await kit.load(ASHA | {"person_linkedin_url": f"{PROFILE}asha"})
    await kit.load(ASHA | {"title": "Chief Executive Officer"}, date="2026-01-01")

    await kit.undo(bridge)

    other, asha = await kit.people()
    assert (other["full_name"], other["title"]) == ("A Rao", None)
    assert "primary_email" not in other
    assert asha["title"] == "Chief Executive Officer"


async def test_an_undo_keeps_a_merge_that_a_later_batch_also_needs(kit: Kit) -> None:
    await kit.load(ASHA)
    await kit.load({"full_name": "A Rao", "person_linkedin_url": f"{PROFILE}asha"})
    both = ASHA | {"person_linkedin_url": f"{PROFILE}asha"}
    first = await kit.load(both)
    second = await kit.load(both)

    await kit.undo(first)
    assert len(await kit.people()) == 1

    await kit.undo(second)
    assert len(await kit.people()) == 2


async def test_people_follow_their_company_through_two_merges_and_back(kit: Kit) -> None:
    linkedin = "https://www.linkedin.com/company/acme/"
    cin = "U72200KA2015PTC082988"
    person = {"full_name": "Asha Rao", "primary_email": "asha@acme.example", "city": "Pune"}
    await kit.load(person | {"company_linkedin_url": linkedin, "company_name": "One"})
    await kit.load({"company_name": "Two", "domain": "acme.example"})
    await kit.load({"company_name": "Three", "cin": cin})
    await kit.load({"domain": "acme.example", "company_linkedin_url": linkedin})
    last = await kit.load({"domain": "acme.example", "cin": cin})
    # This batch gives the person no company.
    await kit.load(person | {"title": "Sales Manager"})

    [company] = await kit.companies()
    [asha] = await kit.people()
    assert asha["company_id"] == company["id"]

    await kit.undo(last)

    [asha] = await kit.people()
    companies = {row["id"]: row for row in await kit.companies()}
    assert len(companies) == 2
    assert companies[asha["company_id"]]["company_linkedin_url"]


async def test_an_undo_gives_a_key_to_the_other_record_that_has_it(kit: Kit) -> None:
    first = await kit.load(ASHA | {"person_linkedin_url": f"{PROFILE}asha-one"})
    await kit.load(ASHA | {"person_linkedin_url": f"{PROFILE}asha-two"})
    assert (len(await kit.people()), await kit.pairs()) == (2, 1)

    await kit.undo(first)

    assert (await kit.run(await kit.add(ASHA | {"city": ""}))).merged == 1
    assert len(await kit.people()) == 1


async def test_two_rows_of_one_person_do_not_mix(kit: Kit) -> None:
    profile = {"full_name": "Asha Rao", "person_linkedin_url": f"{PROFILE}asha"}
    await kit.load(
        profile
        | {
            "title": "Engineer",
            "domain": "acme.example",
            "primary_email": "asha.longer@acme.example",
            "primary_email_status": "valid",
        },
        profile
        | {
            "title": "Regional Sales Manager",
            "domain": "beta.example",
            "primary_email": "a@acme.example",
            "primary_email_status": "undeliverable",
        },
    )

    [person] = await kit.people()
    assert person["primary_email"] == "asha.longer@acme.example"
    assert person["primary_email_status"] == "Deliverable"
    assert (person["title"], person["domain"]) == ("Regional Sales Manager", "beta.example")


async def test_a_name_and_a_city_do_not_join_two_different_emails(kit: Kit) -> None:
    await kit.load(ASHA)
    await kit.load(ASHA | {"primary_email": "asha.rao2@acme.example"})
    assert (len(await kit.people()), await kit.pairs()) == (2, 1)

    # One word is not sufficient as a name.
    await kit.load(ASHA | {"full_name": "Ravi", "primary_email": ""})
    await kit.load(ASHA | {"full_name": "Ravi", "primary_email": "", "title": "CEO"})
    assert len(await kit.people()) == 4


async def test_a_legal_name_is_sufficient_for_a_company(kit: Kit) -> None:
    counts = await kit.run(await kit.add({"legal_name": "Acme Ltd"}))

    assert counts == Counts(read=1, created=1)
    assert len(await kit.companies()) == 1


async def test_a_second_import_of_rows_without_a_strong_key_creates_nothing(kit: Kit) -> None:
    rows = [
        {"full_name": "Asha Rao", "company_name": "Acme", "city": "Pune"},
        {"full_name": "Ravi Shah", "company_name": "Acme"},
    ]
    await kit.load(*rows)

    counts = await kit.run(await kit.add(*rows))

    assert (counts.created, counts.merged) == (0, 2)
    assert (len(await kit.people()), await kit.pairs()) == (2, 0)


# The findings of the second review.


def someone(number: int, **more: str) -> dict[str, str]:
    return {"full_name": f"Person{number} Rao"} | more


async def test_an_undo_of_a_wrong_merge_separates_only_the_wrong_person(kit: Kit) -> None:
    one, two = "one@acme.example", "two@acme.example"
    await kit.load(
        someone(1, primary_email=one),
        someone(2, primary_email=two),
        someone(3, person_linkedin_url=f"{PROFILE}three"),
    )
    wrong = await kit.load(someone(1, primary_email=one, secondary_email=two))
    await kit.load(someone(3, primary_email=two, person_linkedin_url=f"{PROFILE}three"))
    assert len(await kit.people()) == 1

    await kit.undo(wrong)

    people = await kit.people()
    assert len(people) == 2
    [alone] = [person for person in people if person["primary_email"] == one]
    assert alone["person_linkedin_url"] is None


@pytest.mark.parametrize("wait", [True, False], ids=["created-first", "created-last"])
async def test_a_merge_ends_with_its_last_proof(kit: Kit, wait: bool) -> None:
    both = ASHA | {"person_linkedin_url": f"{PROFILE}asha"}
    early = await kit.add(both) if wait else None
    await kit.load(ASHA, {"full_name": "A Rao", "person_linkedin_url": f"{PROFILE}asha"})
    bridge = await kit.load(both)
    late = early or await kit.add(both)
    await kit.run(late)

    await kit.undo(bridge)
    assert len(await kit.people()) == 1

    await kit.undo(late)
    assert len(await kit.people()) == 2


async def test_do_not_call_follows_the_number_to_a_different_field(kit: Kit) -> None:
    await kit.load(ASHA | {"mobile_phone": MOBILE, "mobile_phone_do_not_call": "yes"})
    await kit.load(ASHA | {"work_phone": MOBILE})

    [person] = await kit.people()
    assert person["work_phone_do_not_call"] is True


ROLE = {
    "full_name": "Front Desk",
    "primary_email": "info@acme.example",
    "primary_email_status": "Catch-All",
}


async def test_a_file_from_before_the_catch_all_value_makes_no_second_person(
    kit: Kit, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first load has the code of that time. No strong key identifies this person."""
    real = load.clean_record

    def old(*args: Any) -> Any:
        record = real(*args)
        record.person.pop("primary_email_catch_all", None)
        getattr(record, "derived", {}).clear()
        return record

    with monkeypatch.context() as patch:
        patch.setattr(load, "clean_record", old)
        await kit.load(ROLE)
    [before] = await kit.people()
    assert "primary_email_catch_all" not in before
    await kit.load(ROLE)
    [person] = await kit.people()
    assert person["primary_email_catch_all"] is True


@pytest.mark.parametrize(
    ("old", "new", "status", "flag"),
    [
        ("Catch-All", "valid", "Deliverable", None),
        ("valid", "Catch-All", "Risky", True),
        # A source without a status says nothing about the domain.
        ("Catch-All", "", "Risky", True),
    ],
)
async def test_the_catch_all_value_goes_with_the_newest_status(
    kit: Kit, old: str, new: str, status: str, flag: bool | None
) -> None:
    await kit.load(ASHA | {"primary_email_status": old}, date="2026-01-01")
    await kit.load(ASHA | {"primary_email_status": new}, date="2026-02-01")
    [person] = await kit.people()
    assert person["primary_email_status"] == status
    assert person.get("primary_email_catch_all") is flag


async def test_a_company_that_did_not_change_is_not_written_again(kit: Kit) -> None:
    """A large file names each company many times."""
    batch = await kit.add(*(ASHA | {"full_name": f"Asha {n}", "primary_email": f"a{n}@acme.example"}
                            for n in range(4)))  # fmt: skip
    await kit.run(batch, chunk=1)
    [company] = await kit.all(
        "SELECT c.changed_at = u.changed_at AS same FROM core.companies c,"
        " (SELECT min(changed_at) AS changed_at FROM core.people) u"
    )
    assert company["same"]
    queued = await kit.all(
        "SELECT 1 FROM core.index_queue q JOIN core.companies c ON c.id = q.record_id"
    )
    assert len(queued) == 1
