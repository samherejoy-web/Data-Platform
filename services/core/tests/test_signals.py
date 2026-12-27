"""The signals of the companies: the sources, the records and the search."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
import test_credits
import test_delivery
import test_index
import test_load
from conftest import run_as
from sqlalchemy import text
from test_delivery import Api
from test_index import Index
from test_load import ASHA, Kit
from test_panel import call, staff, status

from prooflead.jobs import WORKER, Queue
from prooflead.signals.adapters import StubSource
from prooflead.signals.models import Detail, Signal, SignalKind
from prooflead.signals.service import FIRST_DAYS, READ, queue_reads, read_source, save
from prooflead.worker import handlers

kit = test_load.kit
index = test_index.index
clock = test_credits.clock
api = test_delivery.api

TODAY = datetime.now(UTC).date()
WHY = "The provider was wrong"


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def signal(kind: str, days: int = 1, company: str = "acme.example", **detail: Any) -> Signal:
    return Signal(company=company, kind=SignalKind(kind), on=ago(days), detail=Detail(**detail))


@pytest.fixture(autouse=True)
async def no_signals(kit: Kit) -> None:
    await run_as(
        kit.urls.superuser,
        "TRUNCATE core.company_signals, core.signal_sources",
        "INSERT INTO core.signal_sources (key, enabled) VALUES ('stub', true)",
    )


async def read(kit: Kit, source: StubSource, key: str = "stub") -> int:
    """As the worker does it."""
    work = handlers(kit.database, kit.storage, kit.cipher, sources={key: source})
    await run_as(kit.urls.superuser, "DELETE FROM core.jobs WHERE kind = 'signals'")
    await queue_reads(kit.database, [key])
    before = (await state(kit))["used"]
    await Queue(kit.database, {READ: work[READ]}).run_one()
    return int((await state(kit))["used"] - before)


async def state(kit: Kit) -> dict[str, Any]:
    [row] = await kit.all("SELECT * FROM core.signal_sources")
    return dict(row)


async def acme(kit: Kit) -> dict[str, Any]:
    [row] = [c for c in await kit.companies() if c["domain"] == "acme.example"]
    return row


async def count(kit: Kit) -> int:
    [row] = await kit.all("SELECT count(*) AS n FROM core.company_signals")
    return int(row["n"])


async def test_the_values_go_to_the_company(kit: Kit) -> None:
    await kit.load(ASHA)
    found: Sequence[Signal] = [
        signal("layoff", 60),
        signal("hiring", 40, open_jobs=90, titles=["Old"]),
        signal("hiring", 3, open_jobs=12, titles=["Data\nEngineer"], locations=["Pune"]),
        signal("expansion", 2),
    ]
    assert await read(kit, StubSource(found)) == 4
    row = await acme(kit)
    assert row["signal_types"] == ["expansion", "hiring", "layoff"]
    assert (row["latest_signal_date"], row["expansion_date"]) == (str(ago(2)), str(ago(2)))
    assert (row["open_jobs"], row["layoff_date"]) == (12, str(ago(60)))
    assert row["job_titles_in_demand"] == ["Data Engineer"]
    # The next import of the company keeps them.
    await kit.load({**ASHA, "legal_name": "Acme Private Limited"})
    assert (await acme(kit))["open_jobs"] == 12


async def test_the_same_signal_is_one_signal(kit: Kit) -> None:
    await kit.load(ASHA)
    source = StubSource([signal("funding"), signal("funding")])
    await read(kit, source)
    await read(kit, source)
    assert await count(kit) == 1


async def test_an_unknown_company_and_a_future_day_make_nothing(kit: Kit) -> None:
    await kit.load(ASHA)
    unknown = [signal("funding", company=c) for c in ("nobody.example", "gmail.com", "not one")]
    async with kit.database.session(WORKER) as session:
        assert await save(session, "stub", [*unknown, signal("funding", -1)]) == set()
    assert (await count(kit), len(await kit.companies())) == (0, 1)


async def test_the_budget_stops_the_read_and_the_next_day_continues(kit: Kit) -> None:
    await kit.load(ASHA)
    await run_as(kit.urls.superuser, "UPDATE core.signal_sources SET daily_budget = 2")
    source = StubSource([signal("funding", days) for days in (30, 20, 10, 5)])
    assert await read(kit, source) == 2
    assert await read(kit, source) == 0
    yesterday = "UPDATE core.signal_sources SET used_on = used_on - 1"
    for _ in range(3):
        await run_as(kit.urls.superuser, yesterday)
        await read(kit, source)
    assert source.asked[:2] == [ago(FIRST_DAYS), ago(20)]
    assert await count(kit) == 4


async def test_a_budget_of_one_day_never_stays_at_the_same_day(kit: Kit) -> None:
    await kit.load(ASHA)
    await run_as(kit.urls.superuser, "UPDATE core.signal_sources SET daily_budget = 1")
    source = StubSource([signal("funding", 30), signal("hiring", 30), signal("ipo", 10)])
    for _ in range(4):
        await read(kit, source)
        await run_as(kit.urls.superuser, "UPDATE core.signal_sources SET used_on = used_on - 1")
    assert "ipo" in (await acme(kit))["signal_types"]


async def test_a_fault_keeps_the_good_part_and_stops(kit: Kit) -> None:
    await kit.load(ASHA)
    source = StubSource([signal("funding", 9), signal("ipo", 8), signal("layoff", 7)], 2)
    assert await read(kit, source) == 2
    now = await state(kit)
    assert (now["last_fault"], now["read_until"]) == ("ConnectionError", None)
    assert (await acme(kit))["signal_types"] == ["ipo", "funding"]
    # The job is complete, so this day has no second read.
    await queue_reads(kit.database, ["stub"])
    [jobs] = await kit.all("SELECT count(*) AS n FROM core.jobs WHERE kind = 'signals'")
    assert jobs["n"] == 1


async def test_a_new_source_starts_only_after_a_person_starts_it(api: Api) -> None:
    kit = api.kit
    await kit.load(ASHA)
    await run_as(kit.urls.superuser, "TRUNCATE core.signal_sources")
    source = StubSource([signal("funding")])
    assert await read(kit, source) == 0
    assert source.asked == []
    path = "/v1/admin/signal-sources"
    [row] = (await call(api, "GET", path, **staff("operations"))).json()
    assert (row["key"], row["enabled"]) == ("stub", False)
    body = {"enabled": True, "daily_budget": 10, "reason": WHY}
    assert await status(api, "PUT", f"{path}/stub", body, **staff("finance")) == 403
    assert await status(api, "PUT", f"{path}/other", body, **staff()) == 404
    assert await status(api, "PUT", f"{path}/stub", body, **staff()) == 204
    assert await read(kit, source) == 1


async def test_a_person_stops_a_read_that_runs(kit: Kit) -> None:
    await kit.load(ASHA)

    class Stopped(StubSource):
        async def fetch(self, since: date) -> Any:
            await run_as(kit.urls.superuser, "UPDATE core.signal_sources SET enabled = false")
            yield signal("funding")

    async def rebuild(*args: Any) -> None:
        raise AssertionError

    assert await read_source(kit.database, rebuild, "stub", Stopped([])) == 0
    assert await count(kit) == 0


async def test_a_removed_signal_goes_away_and_stays_away(api: Api) -> None:
    kit = api.kit
    await kit.load(ASHA)
    source = StubSource([signal("funding", stage="Series A"), signal("ipo")])
    await read(kit, source)
    company = (await acme(kit))["id"]
    shown = (await call(api, "GET", f"/v1/companies/{company}/signals")).json()
    assert [one["kind"] for one in shown] == ["funding", "ipo"]
    assert shown[0]["detail"] == {"stage": "Series A"}
    path = f"/v1/admin/companies/{company}/signals"
    rows = (await call(api, "GET", path, **staff("operations"))).json()
    [funding] = [row["id"] for row in rows if row["kind"] == "funding"]
    remove = f"/v1/admin/signals/{funding}/remove"
    assert await status(api, "POST", remove, {"reason": WHY}, **staff("support")) == 403
    assert await status(api, "POST", remove, {"reason": WHY}, **staff("operations")) == 204
    assert await status(api, "POST", remove, {"reason": WHY}, **staff("operations")) == 404
    await read(kit, source)
    assert (await acme(kit))["signal_types"] == ["ipo"]
    assert len((await call(api, "GET", f"/v1/companies/{company}/signals")).json()) == 1


async def test_an_undo_removes_the_signals_of_a_company(kit: Kit) -> None:
    batch = await kit.load(ASHA)
    await read(kit, StubSource([signal("funding")]))
    await kit.undo(batch)
    assert (await count(kit), await kit.companies()) == (0, [])


async def test_a_signal_changes_the_search(index: Index) -> None:
    await index.kit.load(ASHA)
    await index.copy()
    await read(index.kit, StubSource([signal("hiring", open_jobs=5)]))
    await index.copy()
    [person] = (await index.all()).values()
    [company] = (await index.all("companies")).values()
    for document in (person, company):
        assert document["signal_types"] == ["hiring"]
        assert document["latest_signal_date"] == str(ago(1))


async def test_the_role_of_the_app_has_no_signals_without_staff_rights(kit: Kit) -> None:
    from prooflead.db import AccessContext, Role

    await kit.load(ASHA)
    await read(kit, StubSource([signal("funding")]))
    async with kit.database.session(AccessContext("u", "a", Role.owner, None, False)) as session:
        assert await session.scalar(text("SELECT count(*) FROM core.company_signals")) == 0
