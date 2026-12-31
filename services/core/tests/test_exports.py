"""Exports with the real database. The storage and the email check are stubs."""

import asyncio
import csv
import hashlib
import io
import json
import time
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import test_credits
import test_delivery
import test_load
from conftest import claims, run_as, sign
from openpyxl import load_workbook
from sqlalchemy.exc import DBAPIError
from test_delivery import EMAIL, GOOD, MOBILE, RAVI, SECOND, Api, change, set_card, set_plan

from prooflead.checks.email import Check, NoEmailCheck, Status, Wait
from prooflead.credits import service as credits
from prooflead.exports import run as work
from prooflead.exports.files import make_file
from prooflead.exports.models import Format
from prooflead.exports.run import ExportWork, queue_due, remove_old_files
from prooflead.jobs import WORKER
from prooflead.worker import make_queue

kit = test_load.kit
clock = test_credits.clock
api = test_delivery.api
URL = "/v1/exports"
COLUMNS = ["full_name", "title", EMAIL]


class Files:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def put(self, key: str, data: bytes) -> None:
        self.data[key] = data

    async def get(self, key: str) -> bytes | None:
        return self.data.get(key)

    async def exists(self, key: str) -> bool:
        return key in self.data

    async def delete(self, key: str) -> None:
        self.data.pop(key, None)


class Checks:
    """Gives the status of each address, and Deliverable for the others."""

    def __init__(self, **known: Check) -> None:
        self.known = known
        self.asked: list[str] = []
        self.during: Callable[[], Any] | None = None

    async def check(self, address: str) -> Status:
        return Status.deliverable

    async def check_all(self, addresses: Iterable[str], seconds: float = 600) -> dict[str, Check]:
        addresses = list(addresses)
        self.asked += addresses
        if self.during is not None:
            during, self.during = self.during, None
            await during()
        return {
            one: self.known.get(one.partition("@")[0], Check(Status.deliverable, datetime.now(UTC)))
            for one in addresses
        }


class Shop:
    """An account that exports, with its worker."""

    def __init__(self, api: Api) -> None:
        self.api, self.kit = api, api.kit
        self.files, self.checks = Files(), Checks()
        api.app.state.storage = self.files

    def work(self) -> ExportWork:
        return ExportWork(self.kit.database, self.files, self.kit.cipher, self.checks)

    def body(self, ids: Any = None, **more: Any) -> dict[str, Any]:
        base = {
            "entity": "person", "ids": ids, "columns": COLUMNS, "format": "csv",
            "key": uuid.uuid4().hex, "max_credits": 10_000,
        }  # fmt: skip
        return base | more

    async def order(self, ids: Any = None, **more: Any) -> dict[str, Any]:
        ids = await self.api.ids() if ids is None else ids
        answer = await self.api.post(URL, self.body(ids, **more))
        assert answer.status_code == 201, answer.text
        found: dict[str, Any] = answer.json()
        return found

    async def get(self, path: str, **who: Any) -> Any:
        return await self.api.http.get(
            f"{URL}{path}",
            headers={"authorization": f"Bearer {sign(claims(**who))}"},
        )

    async def read(self, one: str) -> dict[str, Any]:
        answer = await self.get(f"/{one}")
        assert answer.status_code == 200, answer.text
        found: dict[str, Any] = answer.json()
        return found

    async def run(self, ids: Any = None, **more: Any) -> dict[str, Any]:
        one = (await self.order(ids, **more))["id"]
        await self.work().run(uuid.UUID(one))
        return await self.read(one)

    async def table(self, one: str) -> list[dict[str, str]]:
        answer = await self.get(f"/{one}/file")
        assert answer.status_code == 200, answer.text
        return list(csv.DictReader(io.StringIO(answer.content.decode("utf-8-sig"))))

    async def money(self) -> tuple[int, int]:
        """The available credits, and the held credits."""
        async with self.kit.database.session(WORKER) as session:
            found = await credits.balance(session, "a")
        return found.available, found.held

    async def give(self, amount: int) -> None:
        async with self.kit.database.session(WORKER) as session:
            await credits.grant(session, "a", amount, credits.Source.staff, "test", None)


@pytest.fixture
async def shop(api: Api) -> Shop:
    await set_plan(api.kit)
    return Shop(api)


def people(count: int, **more: str) -> list[dict[str, str]]:
    return [
        GOOD | {"full_name": f"Person {n:03}", EMAIL: f"p{n:03}@acme.example", MOBILE: ""} | more
        for n in range(count)
    ]


# The normal way


async def test_an_export_delivers_the_file_and_takes_the_price(shop: Shop) -> None:
    await shop.kit.load(GOOD, RAVI)
    made = await shop.order()
    assert (made["status"], made["total"], made["max_credits"]) == ("running", 2, 2)
    assert await shop.money() == (23, 2)
    await shop.work().run(uuid.UUID(made["id"]))

    done = await shop.read(made["id"])
    assert (done["status"], done["delivered"], done["charged"]) == ("complete", 2, 2)
    assert await shop.money() == (23, 0)
    rows = await shop.table(made["id"])
    assert sorted(row["Full name"] for row in rows) == ["Asha Rao", "Ravi Nair"]
    assert {list(row.values())[2] for row in rows} == {GOOD[EMAIL], RAVI[EMAIL]}


async def test_a_file_of_people_has_the_values_of_the_company(shop: Shop) -> None:
    firm = {"company_name": "Acme Ltd", "domain": "acme.example", "employee_count": "120"}
    await shop.kit.load(GOOD | firm)
    done = await shop.run(columns=["full_name", "company_name", "domain", "employee_count"])
    (row,) = await shop.table(done["id"])
    assert (row["Company name"], row["Employees"]) == ("Acme Ltd", "120")
    assert "" not in row.values()


async def test_only_good_emails_go_out_and_the_report_says_why(shop: Shop) -> None:
    """F3-E01, F3-E07."""
    await shop.kit.load(*people(5))
    shop.checks.known = {
        "p001": Check(Status.undeliverable),
        "p002": Check(Status.unknown),
        "p003": Check(Status.risky, catch_all=True),
    }
    done = await shop.run()
    assert (done["delivered"], done["charged"]) == (2, 2)
    assert done["left_out"] == {"undeliverable": 1, "unknown": 1, "catch_all": 1}
    assert await shop.money() == (23, 0)

    # The person selects the uncertain emails. The two old records are free.
    done = await shop.run(allow_unknown=True)
    assert (done["delivered"], done["charged"]) == (4, 2)


async def test_a_fresh_status_needs_no_check(shop: Shop) -> None:
    await shop.kit.load(*people(2))
    await run_as(
        shop.kit.urls.superuser,
        "UPDATE core.people SET primary_email_last_checked_date = current_date"
        " - CASE WHEN full_name = 'Person 000' THEN 3 ELSE 40 END",
    )
    assert (await shop.run())["delivered"] == 2
    assert shop.checks.asked == ["p001@acme.example"]


async def test_the_columns_show_the_new_status(shop: Shop) -> None:
    await shop.kit.load(*people(1))
    checked = datetime(2026, 12, 20, tzinfo=UTC)
    shop.checks.known = {"p000": Check(Status.risky, checked)}
    columns = [EMAIL, "primary_email_status", "primary_email_last_checked_date"]
    done = await shop.run(columns=columns)
    [row] = await shop.table(done["id"])
    assert list(row.values())[1:] == ["Risky", "2026-12-20"]


async def test_without_a_reacher_server_an_old_status_is_unknown(shop: Shop) -> None:
    await shop.kit.load(GOOD)
    shop.checks = NoEmailCheck()  # type: ignore[assignment]
    done = await shop.run()
    assert (done["delivered"], done["charged"], done["left_out"]) == (0, 0, {"unknown": 1})


# The order


async def test_the_same_key_gives_the_same_export(shop: Shop) -> None:
    """F3-E02."""
    await shop.kit.load(GOOD)
    body = shop.body(await shop.api.ids())
    answers = await asyncio.gather(*(shop.api.post(URL, body) for _ in range(4)))
    assert {answer.status_code for answer in answers} == {201}
    assert len({answer.json()["id"] for answer in answers}) == 1
    assert await shop.money() == (24, 1)
    assert await shop.api.fault(body | {"format": "json"}, URL) == (409, "key_reused")


async def test_two_exports_race_for_the_last_credits(shop: Shop) -> None:
    """F3-E03."""
    await shop.kit.load(*people(20))
    ids = await shop.api.ids()
    answers = await asyncio.gather(*(shop.api.post(URL, shop.body(ids)) for _ in range(3)))
    assert sorted(answer.status_code for answer in answers) == [201, 402, 402]
    assert await shop.money() == (5, 20)


async def test_a_higher_price_needs_a_new_confirmation(shop: Shop) -> None:
    """F3-E15."""
    await shop.kit.load(GOOD, RAVI)
    ids = await shop.api.ids()
    price = await shop.api.post(f"{URL}/price", {"entity": "person", "ids": ids,
                                                "columns": [EMAIL, MOBILE]})  # fmt: skip
    assert price.json() == {"records": 2, "max_credits": 12, "available": 25}
    await set_card(shop.kit, mobile_phone=6)
    body = shop.body(ids, columns=[EMAIL, MOBILE], max_credits=12)
    assert await shop.api.fault(body, URL) == (409, "price_changed")
    assert await shop.money() == (25, 0)


async def test_the_confirmed_prices_stay(shop: Shop) -> None:
    await shop.kit.load(GOOD)
    one = (await shop.order())["id"]
    await set_card(shop.kit, email_record=9)
    await shop.work().run(uuid.UUID(one))
    assert (await shop.read(one))["charged"] == 1


async def test_a_new_account_gets_25_records_and_not_more(shop: Shop) -> None:
    """F3-E17: the refusal comes before the hold."""
    await set_plan(shop.kit, status="pending")
    await shop.give(100)
    await shop.kit.load(*people(26))
    ids = await shop.api.ids()
    assert await shop.api.fault(shop.body(ids), URL) == (403, "approval_needed")
    assert (await shop.money())[1] == 0
    assert (await shop.run(ids[:25]))["delivered"] == 25
    assert await shop.api.fault(shop.body(ids[25:]), URL) == (403, "approval_needed")
    # The records that the account has stay free.
    assert (await shop.run(ids[:25]))["charged"] == 0


async def test_the_daily_limit(shop: Shop) -> None:
    await set_card(shop.kit, daily_export_limit=2)
    await shop.kit.load(*people(3))
    ids = await shop.api.ids()
    assert await shop.api.fault(shop.body(ids), URL) == (403, "daily_limit")
    # Two orders, each below the limit: the second one stops, and it takes no credits.
    first, second = [await shop.order(ids[:2]), await shop.order(ids[1:])]
    await shop.work().run(uuid.UUID(first["id"]))
    await shop.work().run(uuid.UUID(second["id"]))
    done = await shop.read(second["id"])
    assert (done["status"], done["fault"], done["charged"]) == ("stopped", "daily_limit", 0)
    assert done["left_out"] == {"daily_limit": 2}
    assert (await shop.money())[1] == 0


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"ids": None}, "body"),
        ({"count": 5}, "body"),
        ({"columns": ["nothing"]}, "fields.0"),
        ({"columns": []}, "columns"),
        ({"format": "pdf"}, "format"),
    ],
)
async def test_a_wrong_order_is_refused(shop: Shop, change: dict[str, Any], field: str) -> None:
    await shop.kit.load(GOOD)
    answer = await shop.api.post(URL, shop.body(await shop.api.ids()) | change)
    assert answer.status_code == 422, answer.text
    assert list(answer.json()["error"]["fields"]) == [field]


async def test_a_field_that_staff_closed_for_exports(shop: Shop) -> None:
    await shop.kit.load(GOOD)
    await run_as(
        shop.kit.urls.superuser, "UPDATE core.field_defs SET exportable = false WHERE key = 'title'"
    )
    answer = await shop.api.post(URL, shop.body(await shop.api.ids()))
    assert list(answer.json()["error"]["fields"]) == ["columns.1"]


# Stops and faults


async def test_a_cancel_keeps_what_was_delivered(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F3-E10. The cancel comes while the second group waits for its checks."""
    monkeypatch.setattr(work, "GROUP", 2)
    await shop.kit.load(*people(5))
    one = (await shop.order())["id"]

    async def second() -> None:
        async def cancel() -> None:
            assert (await shop.api.post(f"{URL}/{one}/cancel", None)).status_code == 200

        shop.checks.during = cancel

    shop.checks.during = second
    await shop.work().run(uuid.UUID(one))
    done = await shop.read(one)
    assert (done["status"], done["delivered"], done["charged"]) == ("cancelled", 2, 2)
    assert done["left_out"] == {"cancelled": 3}
    assert await shop.money() == (23, 0)
    assert len(await shop.table(one)) == 2


PLACES = ["_check", "_deliver", "_wait_or_close", "_finish"]


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("after", [False, True])
async def test_a_stop_at_each_place(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, place: str, after: bool
) -> None:
    """F3-E11: no record is charged two times or delivered without a charge."""
    monkeypatch.setattr(work, "GROUP", 2)
    await shop.kit.load(*people(5))
    one = uuid.UUID((await shop.order())["id"])
    real = getattr(ExportWork, place)

    class StopError(Exception):
        pass

    # It stops at each of the first 5 calls, so also in the middle of the groups.
    calls = 0

    async def stop(self: ExportWork, *given: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls % 2 and not after:
            raise StopError
        result = await real(self, *given)
        if calls % 2:
            raise StopError
        return result

    monkeypatch.setattr(ExportWork, place, stop)
    for _ in range(20):
        try:
            await shop.work().run(one)
            break
        except StopError:
            continue
    done = await shop.read(str(one))
    assert (done["status"], done["delivered"], done["charged"]) == ("complete", 5, 5)
    assert sum(await shop.api.charges()) == 5
    assert await shop.money() == (20, 0)
    assert len(await shop.table(str(one))) == 5


async def test_two_workers_deliver_each_record_one_time(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(work, "GROUP", 3)
    await shop.kit.load(*people(8))
    one = uuid.UUID((await shop.order())["id"])
    await asyncio.gather(*(shop.work().run(one) for _ in range(3)))
    done = await shop.read(str(one))
    assert (done["delivered"], done["charged"]) == (8, 8)
    assert sum(await shop.api.charges()) == 8


async def test_an_export_waits_for_an_email_server(shop: Shop) -> None:
    """F3-E04 and F3-E06: the other records go out, and the export continues later."""
    await shop.kit.load(*people(2))
    later = datetime.now(UTC) + timedelta(minutes=15)
    shop.checks.known = {
        "p001": Check(Status.unknown, retry_at=later, wait=Wait.greylisted),
    }
    one = (await shop.order())["id"]
    await shop.work().run(uuid.UUID(one))
    found = await shop.read(one)
    assert (found["status"], found["delivered"]) == ("waiting", 1)
    assert await shop.money() == (23, 1)
    await run_as(shop.kit.urls.superuser, "UPDATE core.jobs SET status = 'done'")
    assert await queue_due(shop.kit.database) == 0

    await run_as(
        shop.kit.urls.superuser,
        "UPDATE core.export_rows SET retry_at = now() - interval '1 second'"
        " WHERE retry_at IS NOT NULL",
        "UPDATE core.exports SET wake_at = now() - interval '1 second'",
    )
    assert await queue_due(shop.kit.database) == 1
    shop.checks.known = {}
    await shop.work().run(uuid.UUID(one))
    assert (await shop.read(one))["delivered"] == 2


async def test_after_a_day_the_email_is_unknown(shop: Shop) -> None:
    await shop.kit.load(*people(1))
    now = datetime.now(UTC)
    shop.checks.known = {
        "p000": Check(Status.unknown, retry_at=now + timedelta(days=9), wait=Wait.outage),
    }
    one = uuid.UUID((await shop.order())["id"])
    late = shop.work()
    late.now = lambda: now + timedelta(hours=25)
    await late.run(one)
    done = await shop.read(str(one))
    assert (done["status"], done["left_out"]) == ("complete", {"unknown": 1})


async def test_a_record_that_goes_away_during_the_checks(shop: Shop) -> None:
    """F3-E13: the last read decides, and it costs nothing."""
    await shop.kit.load(*people(2))

    async def remove() -> None:
        await run_as(
            shop.kit.urls.superuser,
            "UPDATE core.people SET status = 'removed' WHERE full_name = 'Person 000'",
        )

    shop.checks.during = remove
    done = await shop.run()
    assert (done["delivered"], done["charged"], done["left_out"]) == (1, 1, {"removed": 1})


async def test_an_address_that_changes_during_its_check(shop: Shop) -> None:
    """F3-E20: the new address did not get a check, so it is Unknown."""
    await shop.kit.load(*people(1))
    asha = await shop.api.one("Person 000")

    async def other() -> None:
        await change(shop.kit, asha, primary_email="new@acme.example")

    shop.checks.during = other
    done = await shop.run()
    assert (done["delivered"], done["left_out"]) == (0, {"unknown": 1})


async def test_a_suspended_account_gets_nothing_more(shop: Shop) -> None:
    await shop.kit.load(*people(2))
    one = (await shop.order())["id"]
    await set_plan(shop.kit, status="suspended")
    await shop.work().run(uuid.UUID(one))
    done = await shop.read(one)
    assert (done["status"], done["fault"]) == ("stopped", "account_suspended")
    assert (await shop.money())[1] == 0


async def test_a_job_that_fails_each_time_gives_the_hold_back(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.kit.load(*people(2))
    one = (await shop.order())["id"]

    async def broken(*_: Any) -> None:
        raise RuntimeError("p000@acme.example")

    monkeypatch.setattr(ExportWork, "_check", broken)
    queue = make_queue(shop.kit.database, shop.files, shop.kit.cipher)
    queue._retry = 0
    for _ in range(5):
        assert await queue.run_one()
    assert not await queue.run_one()
    found = await shop.read(one)
    assert (found["status"], found["fault"]) == ("finishing", "internal_error")
    assert await shop.money() == (25, 0)
    # The next sweep makes the receipt.
    await run_as(shop.kit.urls.superuser, "UPDATE core.exports SET wake_at = NULL")
    assert await queue_due(shop.kit.database) == 1
    assert await queue.run_one()
    assert (await shop.read(one))["status"] == "stopped"


# Merged records, companies and fields


async def test_a_phone_has_its_extension_and_an_empty_phone_costs_nothing(shop: Shop) -> None:
    await shop.kit.load(GOOD | {MOBILE: "+919812345678"}, RAVI | {MOBILE: ""})
    asha = await shop.api.one()
    await change(shop.kit, asha, mobile_phone_extension="12")
    done = await shop.run(columns=[EMAIL, MOBILE])
    assert done["charged"] == 1 + 5 + 1
    rows = await shop.table(done["id"])
    assert sorted(list(row.values())[1] for row in rows) == ["", "'+919812345678 ext. 12"]


async def test_companies_round_up_one_time(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(work, "GROUP", 2)
    await shop.kit.load(
        *(RAVI | {"company_name": f"Firm {n}", "domain": f"firm{n}.example"} for n in range(6))
    )
    ids = [str(row["id"]) for row in await shop.kit.companies()]
    done = await shop.run(ids, entity="company", columns=["company_name", "domain"])
    assert (done["delivered"], done["charged"], done["max_credits"]) == (6, 2, 2)


async def test_a_merged_record_goes_out_one_time(shop: Shop) -> None:
    linked = {"full_name": "Asha Rao", "person_linkedin_url": f"{test_load.PROFILE}asha-rao"}
    await shop.kit.load(GOOD, linked | {EMAIL: "asha@home.example"})
    ids = await shop.api.ids()
    assert len(ids) == 2
    one = (await shop.order(ids))["id"]
    # This row shows that both are one person.
    await shop.kit.load(GOOD | linked)
    await shop.work().run(uuid.UUID(one))
    done = await shop.read(one)
    assert (done["delivered"], done["charged"], done["left_out"]) == (1, 1, {"duplicate": 1})


# The file


HARD = ['=HYPERLINK("http://x","y")', "+919812345678", "-1+2", "@SUM(A1)", "\t=1", " =1"]


def test_a_csv_cell_is_never_a_formula() -> None:
    data = make_file(Format.csv, [("a", "=A")], [{"a": value} for value in HARD])
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))
    assert rows == [["'=A"], *([f"'{value}"] for value in HARD)]


def test_an_excel_cell_is_never_a_formula() -> None:
    odd = "a\x00b\x1fc"
    data = make_file(Format.xlsx, [("a", "=A"), ("n", "N")], [{"a": v, "n": 7} for v in HARD])
    sheet = load_workbook(io.BytesIO(data)).active
    assert sheet is not None
    cells = [row[0] for row in sheet.iter_rows()]
    assert [cell.value for cell in cells] == ["=A", *HARD]
    assert {cell.data_type for cell in cells} == {"s"}
    assert sheet["B2"].value == 7
    data = make_file(Format.xlsx, [("a", "A")], [{"a": odd}, {"a": "x" * 40_000}])
    sheet = load_workbook(io.BytesIO(data)).active
    assert sheet is not None
    assert sheet["A2"].value == "abc"


def test_a_json_file_keeps_the_types() -> None:
    rows = [{"a": 1, "b": ["x", "y"], "c": True}, {"b": "न"}]
    data = make_file(Format.json, [("a", "A"), ("b", "B"), ("c", "C")], rows)
    assert json.loads(data) == [rows[0], {"a": None, "b": "न", "c": None}]


async def test_the_file_goes_away_after_7_days(shop: Shop) -> None:
    """F3-E16. The receipt stays."""
    await shop.kit.load(GOOD)
    one = (await shop.run())["id"]
    answer = await shop.get(f"/{one}/file")
    assert "attachment" in answer.headers["content-disposition"]
    assert answer.headers["cache-control"] == "private, no-store"
    assert await remove_old_files(shop.kit.database, shop.files) == 0
    await run_as(
        shop.kit.urls.superuser,
        "SET session_replication_role = replica",
        "UPDATE core.exports SET finished_at = finished_at - interval '7 days'",
    )
    assert (await shop.get(f"/{one}/file")).status_code == 410
    assert await remove_old_files(shop.kit.database, shop.files) == 1
    assert shop.files.data == {}
    [row] = await shop.kit.all("SELECT content, content_hash FROM core.export_rows")
    assert row["content"] is None
    assert row["content_hash"] is not None
    assert (await shop.get(f"/{one}/receipt")).json()["delivered"] == 1
    assert (await shop.read(one))["file_until"] is None


# The receipt


async def test_the_receipt_agrees_with_the_file_and_the_ledger(shop: Shop) -> None:
    await shop.kit.load(*people(3))
    shop.checks.known = {"p002": Check(Status.undeliverable)}
    one = (await shop.run())["id"]
    receipt = (await shop.get(f"/{one}/receipt")).json()
    data = (await shop.get(f"/{one}/file")).content
    assert receipt["file"]["sha256"] == hashlib.sha256(data).hexdigest()
    assert receipt["file"]["bytes"] == len(data)
    assert (receipt["delivered"], receipt["credits"]) == (2, sum(await shop.api.charges()))
    assert receipt["left_out"] == {"undeliverable": 1}
    assert receipt["rate_version"] >= 1
    assert "@" not in json.dumps(receipt)

    rows = (await shop.get(f"/{one}/receipt/rows")).json()
    assert [row["state"] for row in rows].count("delivered") == 2
    assert sum(row["credits"] for row in rows) == 2
    rest = (await shop.get(f"/{one}/receipt/rows?after=1&rows=1")).json()
    assert [row["position"] for row in rest] == [2]


async def test_an_export_of_nothing_has_a_receipt(shop: Shop) -> None:
    """F8-E01."""
    await shop.kit.load(*people(1))
    shop.checks.known = {"p000": Check(Status.undeliverable)}
    one = (await shop.run())["id"]
    receipt = (await shop.get(f"/{one}/receipt")).json()
    assert (receipt["delivered"], receipt["credits"], receipt["file"]) == (0, 0, None)
    assert (await shop.get(f"/{one}/file")).status_code == 410


async def test_a_receipt_never_changes(shop: Shop) -> None:
    """F8-E02."""
    await shop.kit.load(GOOD)
    one = (await shop.run())["id"]
    before = (await shop.get(f"/{one}/receipt")).json()
    await shop.work().run(uuid.UUID(one))
    assert (await shop.get(f"/{one}/receipt")).json() == before
    with pytest.raises(DBAPIError, match="never changes"):
        await run_as(shop.kit.urls.superuser, "UPDATE core.exports SET receipt = '{}'")


# Rights


async def test_who_can_read_an_export(shop: Shop) -> None:
    await shop.kit.load(GOOD)
    one = (await shop.run())["id"]

    async def codes(**who: Any) -> list[int]:
        paths = (f"/{one}", f"/{one}/file", f"/{one}/receipt", f"/{one}/receipt/rows")
        return [(await shop.get(path, **who)).status_code for path in paths]

    async def listed(**who: Any) -> int:
        return len((await shop.get("", **who)).json())

    colleague = {"sub": "user-2", "role": "member"}
    billing = {"sub": "user-3", "role": "billing"}
    owner = {"sub": "user-4", "role": "owner"}
    other = {"sub": "user-5", "acc": "b", "role": "owner"}
    assert await codes(**colleague) == [404] * 4
    assert await codes(**billing) == [200, 403, 200, 200]
    assert await codes(**owner) == [200] * 4
    assert await codes(**other) == [404] * 4
    assert [await listed(**who) for who in (colleague, billing, owner, other)] == [0, 1, 1, 0]


async def test_the_database_holds_no_clear_contact_value(shop: Shop) -> None:
    await shop.kit.load(GOOD)
    await shop.run()
    for table in ("exports", "export_rows", "jobs"):
        rows = await shop.kit.all(f"SELECT * FROM core.{table}")  # noqa: S608
        assert rows
        assert GOOD[EMAIL] not in str(rows)


async def test_an_account_cannot_write_its_exports(shop: Shop) -> None:
    await shop.kit.load(GOOD)
    await shop.order()
    ctx = shop.work()._context
    [row] = await shop.kit.all("SELECT * FROM core.exports")

    class One:
        user_id, account_id = row["user_id"], "a"

    async with shop.kit.database.session(ctx(One)) as session:
        changed = await session.execute(
            work.text("UPDATE core.exports SET wake_at = now() RETURNING id")
        )
        assert changed.all() == []


async def test_a_second_email_is_free_in_a_later_export(shop: Shop) -> None:
    await shop.kit.load(GOOD | {SECOND: "asha2@acme.example"})
    assert (await shop.run())["charged"] == 1
    done = await shop.run(columns=[SECOND])
    assert (done["delivered"], done["charged"]) == (1, 0)


# The bounce reports


async def bounced(shop: Shop, address: str, *accounts: str) -> None:
    """A trusted report of each account says that the address does not work."""
    digest = shop.kit.cipher.digest("email", address).hex()
    for account in accounts:
        await run_as(
            shop.kit.urls.superuser,
            "WITH r AS (INSERT INTO core.bounce_reports"  # noqa: S608 - fixed test values
            " (account_id, user_id, file_hash, kind, status, created_at, parsed_at, finished_at)"
            f" VALUES ('{account}', 'user-{account}', '\\x{digest}', 'csv', 'done', now(), now(),"
            " now()) RETURNING id)"
            " INSERT INTO core.bounce_items (report_id, account_id, line, digest, bounced, state,"
            f" reason) SELECT id, '{account}', 1, '\\x{digest}', true, 'refused', 'free' FROM r",
        )


async def test_a_new_check_does_not_remove_the_bounces(shop: Shop) -> None:
    """Two accounts are sure. One account makes the address Risky."""
    await shop.kit.load(*people(3))
    await bounced(shop, "p000@acme.example", "x", "y")
    await bounced(shop, "p001@acme.example", "x")
    done = await shop.run(columns=["full_name", EMAIL, "primary_email_status"])
    assert (done["delivered"], done["charged"]) == (2, 2)
    assert done["left_out"] == {"undeliverable": 1}
    # The result of the check cannot change the answer, so there is no check.
    assert sorted(shop.checks.asked) == ["p001@acme.example", "p002@acme.example"]
    rows = await shop.table(done["id"])
    assert {tuple(row.values())[0::2] for row in rows} == {
        ("Person 001", "Risky"),
        ("Person 002", "Deliverable"),
    }


# The findings of the review


async def test_a_phone_always_has_its_do_not_call_flag(shop: Shop) -> None:
    """The same rule as a reveal: the flag is for the number, in each field that has it."""
    await shop.kit.load(GOOD | {MOBILE: "+919812345678"}, RAVI | {MOBILE: "+919812345679"})
    asha = await shop.api.one()
    await change(shop.kit, asha, mobile_phone_do_not_call=True)
    done = await shop.run(columns=["full_name", MOBILE, EMAIL])
    rows = await shop.table(done["id"])
    flags = {row[list(row)[1]]: row[list(row)[2]] for row in rows}
    assert flags == {"'+919812345678": "Yes", "'+919812345679": "No"}
    receipt = (await shop.get(f"/{done['id']}/receipt")).json()
    assert [item["key"] for item in receipt["columns"]][2] == f"{MOBILE}_do_not_call"


async def test_an_export_without_a_phone_has_no_flag(shop: Shop) -> None:
    await shop.kit.load(GOOD | {MOBILE: "+919812345678"})
    done = await shop.run()
    assert len((await shop.table(done["id"]))[0]) == len(COLUMNS)


async def test_free_repeats_do_not_count_at_the_order(shop: Shop) -> None:
    await shop.kit.load(*people(4))
    ids = await shop.api.ids()
    assert (await shop.run(ids[:3]))["status"] == "complete"
    # These records count for yesterday.
    await run_as(
        shop.kit.urls.superuser,
        "UPDATE core.deliveries SET counted_at = counted_at - interval '1 day'",
    )
    await set_card(shop.kit, daily_export_limit=2)
    again = await shop.run(ids[:3])
    assert (again["status"], again["charged"]) == ("complete", 0)
    assert (await shop.run(ids))["status"] == "complete"


async def test_a_cancel_between_the_count_and_the_wait(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.kit.load(*people(1))
    later = datetime.now(UTC) + timedelta(hours=5)
    shop.checks.known = {"p000": Check(Status.unknown, None, retry_at=later)}
    one = (await shop.order())["id"]

    class Between:
        """Cancels the export after the count, and before the wait is saved."""

        def __init__(self, session: Any) -> None:
            self.session = session

        def __getattr__(self, name: str) -> Any:
            return getattr(self.session, name)

        async def execute(self, statement: Any, values: Any = None) -> Any:
            if statement is work._WAKE:
                async with shop.kit.database.session(WORKER) as other:
                    await credits.lock_account(other, "a")
                    await work.close(
                        other, await work.read_export(other, uuid.UUID(one)), "cancelled"
                    )
            return await self.session.execute(statement, values)

    waits = ExportWork._wait_or_close

    async def cancelled(self: ExportWork, session: Any, row: Any) -> bool:
        return await waits(self, Between(session), row)  # type: ignore[arg-type]

    monkeypatch.setattr(ExportWork, "_wait_or_close", cancelled)
    await shop.work().run(uuid.UUID(one))
    [row] = await shop.kit.all("SELECT status, wake_at FROM core.exports")
    assert (row["status"], row["wake_at"]) == ("closing", None)


async def test_the_receipt_keeps_the_filters_encrypted(shop: Shop) -> None:
    await shop.kit.load(GOOD)
    filters = {"text": "Asha Rao"}
    sealed = shop.kit.cipher.seal(json.dumps(filters))
    one = (await shop.order())["id"]
    await run_as(
        shop.kit.urls.superuser,
        f"UPDATE core.exports SET filters = decode('{sealed.hex()}', 'hex')",  # noqa: S608 - hex
    )
    await shop.work().run(uuid.UUID(one))
    [row] = await shop.kit.all("SELECT CAST(receipt AS text) AS receipt FROM core.exports")
    assert "Asha" not in row["receipt"]
    # The person who can read the receipt sees them.
    assert (await shop.get(f"/{one}/receipt")).json()["filters"] == filters


def test_an_excel_file_is_the_same_each_time() -> None:
    columns, rows = [("a", "A")], [{"a": "x"}, {"a": 2}]
    first = make_file(Format.xlsx, columns, rows)
    time.sleep(2.1)  # A ZIP file holds the time in steps of 2 seconds.
    assert make_file(Format.xlsx, columns, rows) == first


def test_a_list_separator_starts_no_formula() -> None:
    data = make_file(Format.csv, [("a", "A")], [{"a": "x;=1+1"}]).decode("utf-8-sig")
    assert data == '"A"\r\n"x;=1+1"\r\n'


async def test_a_large_file_does_not_stop_the_worker(shop: Shop) -> None:
    columns = [(f"c{number}", f"C{number}") for number in range(40)]
    rows = [{key: f"value {number}" for key, _ in columns} for number in range(1500)]
    longest, last = 0.0, time.monotonic()
    task = asyncio.create_task(work.file_of(Format.xlsx, columns, rows))
    while not task.done():
        await asyncio.sleep(0.01)
        longest, last = max(longest, time.monotonic() - last), time.monotonic()
    data = await task
    assert load_workbook(io.BytesIO(data)).active.max_row == 1501
    assert data == make_file(Format.xlsx, columns, rows)
    assert longest < 0.5


async def test_a_file_that_storage_keeps_does_not_stop_the_others(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.kit.load(*people(2))
    ids = await shop.api.ids()
    first, second = (await shop.run(ids[:1]))["id"], (await shop.run(ids[1:]))["id"]
    await run_as(
        shop.kit.urls.superuser,
        "SET session_replication_role = replica",
        "UPDATE core.exports SET finished_at = finished_at - interval '8 days'",
    )
    delete = shop.files.delete

    async def fails(key: str) -> None:
        if first in key:
            raise OSError("no storage")
        await delete(key)

    monkeypatch.setattr(shop.files, "delete", fails)
    assert await remove_old_files(shop.kit.database, shop.files) == 1
    assert [key for key in shop.files.data if second in key] == []
