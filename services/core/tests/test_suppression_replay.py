"""The replay of the suppression lists after a restore of an old backup."""

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import test_load
from conftest import DatabaseUrls, remove_test_rows
from sqlalchemy import make_url
from test_gates import opened, set_gates
from test_load import Kit
from test_suppression import REASON, STAFF, suppress

from prooflead.control import gates, suppression
from prooflead.control.keys import ACCOUNT_KINDS, Key, Kind, hash_keys
from prooflead.db import AccessContext, StaffRole

SCRIPTS = Path(__file__).parents[3] / "scripts"
OTHER = AccessContext("staff-2", None, None, StaffRole.superadmin, True)
OWNER = AccessContext("user-1", "a", None, None, False)
TABLES = ("suppressions", "suppression_reversals", "account_suppressions", "gate_versions")

kit = test_load.kit


async def lines_of(urls: DatabaseUrls) -> list[str]:
    connection = await _connect(urls)
    try:
        return [row[0] for row in await connection.fetch(_sql("suppression-export.sql"))]
    finally:
        await connection.close()


async def replay(urls: DatabaseUrls, lines: list[str]) -> None:
    """The same steps as scripts/suppression-replay.sh, in one transaction."""
    connection = await _connect(urls)
    try:
        async with connection.transaction():
            await connection.execute("CREATE TEMP TABLE suppression_lines (line jsonb)")
            await connection.executemany(
                "INSERT INTO suppression_lines VALUES (CAST($1 AS jsonb))",
                [(line,) for line in lines],
            )
            await connection.execute(_sql("suppression-replay.sql"))
    finally:
        await connection.close()


async def _connect(urls: DatabaseUrls) -> Any:
    url = make_url(urls.superuser).set(drivername="postgresql")
    return await asyncpg.connect(url.render_as_string(hide_password=False))


def _sql(name: str) -> str:
    return (SCRIPTS / name).read_text()


async def state(kit: Kit) -> list[list[dict[str, Any]]]:
    """All rows, without the mark of the worker."""
    tables = [await kit.all(f"SELECT * FROM core.{name} ORDER BY id") for name in TABLES]  # noqa: S608 - fixed names
    return [[{k: v for k, v in row.items() if k != "matched_at"} for row in t] for t in tables]


async def end_entry(kit: Kit, entry: int) -> None:
    async with kit.database.session(STAFF) as session:
        reversal = await suppression.reverse(session, STAFF, entry, REASON)
    async with kit.database.session(OTHER) as session:
        await suppression.approve_reversal(session, OTHER, reversal.id)


async def own(kit: Kit, value: str) -> None:
    keys = hash_keys(kit.cipher, [Key(kind=Kind.email, value=value)], ACCOUNT_KINDS)
    async with kit.database.session(OWNER) as session:
        await suppression.suppress_own(session, OWNER, "a", keys.good)


async def test_the_newer_entries_come_back(kit: Kit) -> None:
    await suppress(kit, "old@a.example", "ended@a.example")
    await suppress(kit, "+919876543210", kind="phone")
    await own(kit, "own@a.example")
    backup = await lines_of(kit.urls)
    before = await state(kit)

    # After the backup: new entries, the end of an old entry, and the same address again.
    [ended] = await kit.all("SELECT id FROM core.suppressions ORDER BY id OFFSET 1 LIMIT 1")
    await end_entry(kit, ended["id"])
    await suppress(kit, "ended@a.example", "new@a.example")
    await suppress(kit, "+14155552671", kind="phone")
    await own(kit, "own-new@a.example")
    [mine] = await kit.all("SELECT min(id) AS id FROM core.account_suppressions")
    async with kit.database.session(OWNER) as session:
        await suppression.remove_own(session, OWNER, "a", mine["id"])
    newest, after = await lines_of(kit.urls), await state(kit)
    assert after != before

    await remove_test_rows(kit.urls)
    await replay(kit.urls, backup)
    assert await state(kit) == before
    await replay(kit.urls, newest)
    assert await state(kit) == after
    # The worker must find the records of each entry that began or ended after the backup.
    waiting = await kit.all("SELECT id FROM core.suppressions WHERE matched_at IS NULL")
    assert ended["id"] in [row["id"] for row in waiting]
    # The next entry gets a new ID.
    assert await suppress(kit, "next@a.example") == 1


async def test_a_closed_market_stays_closed(kit: Kit) -> None:
    """A restore of an old backup must not open a market again."""
    await set_gates(kit, opened("US"))
    newest = await lines_of(kit.urls)
    await remove_test_rows(kit.urls)
    await replay(kit.urls, newest)
    async with kit.database.session(STAFF) as session:
        assert await gates.active(session) == opened("US")
    # Staff can change the gates after the restore.
    await set_gates(kit, opened("IN"))


async def test_without_a_newer_list_all_markets_close(kit: Kit) -> None:
    connection = await _connect(kit.urls)
    try:
        await connection.execute(_sql("close-markets.sql"))
    finally:
        await connection.close()
    async with kit.database.session(STAFF) as session:
        found = await gates.active(session)
    # The refused countries of the buyers stay.
    assert (found.open, "DE" in found.refused_buyers) == ([], True)
    await set_gates(kit, opened("IN"))


async def test_an_old_file_removes_nothing(kit: Kit) -> None:
    await suppress(kit, "old@a.example")
    old = await lines_of(kit.urls)
    [entry] = await kit.all("SELECT id FROM core.suppressions")
    await end_entry(kit, entry["id"])
    await suppress(kit, "new@a.example")
    after = await state(kit)
    await replay(kit.urls, old)
    assert await state(kit) == after


async def test_a_damaged_file_stops_the_restore(kit: Kit) -> None:
    await suppress(kit, "one@a.example", "two@a.example")
    lines = await lines_of(kit.urls)
    before = await state(kit)
    for bad in ([], lines[:-1], lines[1:]):
        with pytest.raises(asyncpg.RaiseError, match="not complete"):
            await replay(kit.urls, bad)
    assert await state(kit) == before


async def test_lists_of_a_different_history_stop_the_restore(kit: Kit) -> None:
    await suppress(kit, "one@a.example")
    lines = [json.loads(line) for line in await lines_of(kit.urls)]
    # The same ID, but a different value.
    lines[0]["row"]["digest"] = "\\x" + "ab" * 32
    before = await state(kit)
    with pytest.raises(asyncpg.RaiseError, match="different history"):
        await replay(kit.urls, [json.dumps(line) for line in lines])
    assert await state(kit) == before
