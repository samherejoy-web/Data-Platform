"""The tables of the records. test_load.py tests the code that writes them."""

import uuid
from collections.abc import AsyncIterator

import pytest
from conftest import DatabaseUrls, clear_records
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from prooflead.db import AccessContext, Database, Role
from prooflead.fields.models import CONTACT_TYPES, Storage
from prooflead.fields.seed import starting_fields
from prooflead.jobs import WORKER

MEMBER = AccessContext("user-1", "a", Role.member, None, False)
TABLES = ("companies", "people", "record_keys", "company_closure")


@pytest.fixture
async def records(database: Database, database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    await clear_records(database_urls)
    company, person = uuid.uuid4(), uuid.uuid4()
    async with database.session(WORKER) as session:
        for statement in (
            "INSERT INTO core.companies (id, company_name) VALUES (:company, 'Acme')",
            "INSERT INTO core.people (id, company_id, full_name) VALUES (:person, :company, 'A')",
            "INSERT INTO core.record_keys (kind, digest, entity, record_id, batch_id)"
            " VALUES ('email', '\\x01', 'person', :person, :person)",
            "INSERT INTO core.company_closure VALUES (:company, :company, 0)",
        ):
            await session.execute(text(statement), {"company": company, "person": person})
    yield database


@pytest.mark.parametrize("table", TABLES)
async def test_a_customer_cannot_read_the_records(records: Database, table: str) -> None:
    count = text(f"SELECT count(*) FROM core.{table}")  # noqa: S608 - a fixed name

    async with records.session(WORKER) as session:
        assert await session.scalar(count) == 1
    async with records.session(MEMBER) as session:
        assert await session.scalar(count) == 0


async def test_a_partition_does_not_open_a_way_around(records: Database) -> None:
    # Row security of a parent does not apply to a direct read of a partition.
    async with records.session(MEMBER) as session:
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text("SELECT * FROM core.people_00"))


@pytest.mark.parametrize("table", TABLES)
async def test_each_table_has_64_partitions(records: Database, table: str) -> None:
    async with records.session(WORKER) as session:
        count = await session.scalar(
            text("SELECT count(*) FROM pg_inherits WHERE inhparent = CAST(:name AS regclass)"),
            {"name": f"core.{table}"},
        )
    assert count == 64


@pytest.mark.parametrize(("table", "entity"), [("people", "person"), ("companies", "company")])
async def test_each_column_field_has_a_column(records: Database, table: str, entity: str) -> None:
    async with records.session(WORKER) as session:
        columns = set(
            await session.scalars(
                text(
                    "SELECT attname FROM pg_attribute"
                    " WHERE attrelid = CAST(:name AS regclass) AND attnum > 0"
                ),
                {"name": f"core.{table}"},
            )
        )
    fields = [f for f in starting_fields() if f.entity == entity and f.storage == Storage.column]

    assert {f.key for f in fields if f.type not in CONTACT_TYPES} <= columns
    # An email or a phone number has no column of its own. It is in the encrypted column.
    assert not {f.key for f in starting_fields() if f.type in CONTACT_TYPES} & columns
    assert "contacts" in columns


async def test_one_key_leads_to_one_record(records: Database) -> None:
    with pytest.raises(DBAPIError, match="duplicate key"):
        async with records.session(WORKER) as session:
            await session.execute(
                text(
                    "INSERT INTO core.record_keys (kind, digest, entity, record_id, batch_id)"
                    " VALUES ('email', '\\x01', 'person', :id, :id)"
                ),
                {"id": uuid.uuid4()},
            )
