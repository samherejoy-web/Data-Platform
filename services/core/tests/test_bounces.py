"""Bounce reports from the upload to the returned credits, with the real database."""

import asyncio
import json
import logging
import uuid
from typing import Any

import httpx2
import pytest
import test_credits
import test_delivery
import test_load
from conftest import DatabaseUrls, claims, run_as, sign
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_credits import Clock
from test_delivery import EMAIL, GOOD, SECOND, Api, set_card, set_plan

from prooflead import worker
from prooflead.bounces import service
from prooflead.credits import service as credits
from prooflead.db import AccessContext, Role
from prooflead.jobs import WORKER
from prooflead.logging import JsonFormatter

kit = test_load.kit
clock = test_credits.clock
api = test_delivery.api

HARD = "5.1.1"
B = {"acc": "b", "sub": "user-2"}
FINANCE: dict[str, Any] = {"staff": "finance", "mfa": True, "sub": "staff-1", "acc": None}
FINANCE["role"] = None


def address(number: int) -> str:
    return f"person{number}@acme.example"


def report(*numbers: int, code: str = HARD) -> str:
    return "email,code\n" + "".join(f"{address(number)},{code}\n" for number in numbers)


class Bounces:
    def __init__(self, api: Api, clock: Clock) -> None:
        self.api, self.kit, self.clock = api, api.kit, clock

    async def load(self, count: int = 8) -> None:
        await self.kit.load(
            *(GOOD | {"full_name": f"Person {n}", EMAIL: address(n)} for n in range(count))
        )

    async def buy(self, *numbers: int, fields: Any = (EMAIL,), **who: Any) -> None:
        ids = [await self.api.one(f"Person {n}") for n in numbers]
        answer = await self.api.post("/v1/reveal", self.api.body(ids, fields), **who)
        assert answer.status_code == 200, answer.text

    async def send(self, data: str | bytes, kind: str = "csv", **who: Any) -> httpx2.Response:
        headers = {"authorization": f"Bearer {sign(claims(**who))}"}
        return await self.api.http.post(f"/v1/bounces?type={kind}", content=data, headers=headers)

    async def get(self, path: str, **who: Any) -> httpx2.Response:
        headers = {"authorization": f"Bearer {sign(claims(**who))}"}
        return await self.api.http.get(path, headers=headers)

    async def work(self) -> None:
        queue = worker.make_bounce_queue(self.kit.database, self.kit.cipher)
        while await queue.run_one():
            pass

    async def read(self, one: str, **who: Any) -> dict[str, Any]:
        answer = await self.get(f"/v1/bounces/{one}", **who)
        assert answer.status_code == 200, answer.text
        result: dict[str, Any] = answer.json()
        return result

    async def report(self, data: str | bytes, kind: str = "csv", **who: Any) -> dict[str, Any]:
        """Sends a report, runs the worker and reads the result."""
        answer = await self.send(data, kind, **who)
        assert answer.status_code == 202, answer.text
        await self.work()
        return await self.read(answer.json()["id"], **who)

    async def decide(self, one: str, approve: bool, **who: Any) -> httpx2.Response:
        body = {"approve": approve, "reason": "I looked at it"}
        return await self.api.post(f"/v1/admin/bounces/{one}/decision", body, **(FINANCE | who))

    async def returns(self) -> list[int]:
        rows = await self.kit.all(
            "SELECT credits FROM core.credit_ledger WHERE kind = 'give_back' ORDER BY id"
        )
        return [row["credits"] for row in rows]

    async def status(self, number: int = 0) -> str:
        people = {p["full_name"]: p for p in await self.kit.people()}
        return str(people[f"Person {number}"]["primary_email_status"])

    async def check(self, number: int, status: str) -> None:
        async with self.kit.database.session(WORKER) as session:
            await session.execute(
                text(
                    "INSERT INTO core.email_checks (digest, status, checked_at)"
                    " VALUES (:digest, :status, :at)"
                ),
                {
                    "digest": self.kit.cipher.digest("email", address(number)),
                    "status": status,
                    "at": self.clock.now,
                },
            )


def counts(found: dict[str, Any]) -> dict[str, dict[str, int]]:
    return {
        state: {item["reason"]: item["count"] for item in found[state]["reasons"]}
        for state in ("accepted", "refused", "waiting")
        if found[state]["count"]
    }


@pytest.fixture
async def new(api: Api, clock: Clock) -> Bounces:
    """Two accounts that got four addresses each and are not 7 days old."""
    found = Bounces(api, clock)
    await found.load()
    await found.buy(0, 1, 2, 3)
    await found.buy(0, 1, 2, 3, **B)
    return found


@pytest.fixture
async def old(new: Bounces) -> Bounces:
    """The same accounts after 7 days."""
    new.clock.move(days=7)
    return new


async def test_a_hard_bounce_returns_the_credit(old: Bounces) -> None:
    found = await old.report(report(0))
    assert (found["status"], found["credits"]) == ("done", 1)
    assert counts(found) == {"accepted": {"returned": 1}}
    assert await old.returns() == [1]
    [charge] = await old.kit.all(
        "SELECT c.account_id FROM core.credit_ledger g JOIN core.credit_ledger c"
        " ON c.id = g.charge_id"
    )
    assert charge["account_id"] == "a"


async def test_each_line_has_a_reason(old: Bounces) -> None:
    lines = (
        f"email,code\n{address(0)},5.1.1\n{address(1)},5.7.1\n{address(2)},5.2.2\n"
        f"{address(3)},4.2.0\ntyped@else.example,5.1.1\nnonsense,5.1.1\n{address(0)},5.1.1\n"
    )
    found = await old.report(lines)
    assert counts(found) == {
        "accepted": {"returned": 1},
        "refused": {
            "blocked": 1,
            "mailbox_full": 1,
            "soft_bounce": 1,
            "not_delivered": 1,
            "bad_address": 1,
            "duplicate": 1,
        },
    }
    assert [(line["line"], line["reason"]) for line in found["lines"]][:2] == [
        (3, "blocked"),
        (4, "mailbox_full"),
    ]
    blocked = next(i for i in found["refused"]["reasons"] if i["reason"] == "blocked")
    assert "https://" in blocked["message"]
    assert "verif" not in json.dumps(found).lower()
    # Only the hard bounce of a delivered address is a fact about the record.
    assert [await old.status(n) for n in range(4)] == ["Risky"] + ["Deliverable"] * 3


async def test_a_covered_address_that_the_account_did_not_get(api: Api, clock: Clock) -> None:
    found = Bounces(api, clock)
    await api.kit.load(GOOD | {"full_name": "Person 0", SECOND: address(9)})
    await found.buy(0, fields=(EMAIL, SECOND))  # The second address is Unknown.
    clock.move(days=8)
    assert counts(await found.report(report(9))) == {"refused": {"not_delivered": 1}}
    assert await found.returns() == []


async def test_the_limit_is_fourteen_days(old: Bounces) -> None:
    old.clock.move(days=7)
    assert counts(await old.report(report(0))) == {"accepted": {"returned": 1}}
    old.clock.move(seconds=1)
    assert counts(await old.report(report(1))) == {"refused": {"too_old": 1}}
    # The record is still worse.
    assert await old.status(1) == "Risky"


async def test_the_newest_charge_pays(old: Bounces) -> None:
    await set_card(old.kit, repeat_free_months=0, email_record=3)
    await old.buy(0)
    found = await old.report(report(0))
    # The price at the charge counts, and not the first charge or the present price.
    await set_card(old.kit, email_record=9)
    assert (found["credits"], await old.returns()) == (3, [3])


async def test_a_free_delivery_has_nothing_to_return(old: Bounces) -> None:
    await set_card(old.kit, email_record=0)
    await old.buy(4)
    assert counts(await old.report(report(4))) == {"refused": {"no_charge": 1}}


async def test_a_record_gets_one_return(old: Bounces) -> None:
    await old.report(report(0))
    second = await old.report(report(0) + "\n")
    assert counts(second) == {"refused": {"already_returned": 1}}
    assert await old.returns() == [1]


async def test_two_addresses_of_one_record_get_one_return(api: Api, clock: Clock) -> None:
    found = Bounces(api, clock)
    await found.load(8)
    await api.kit.load(GOOD | {"full_name": "Person 9", EMAIL: address(9), SECOND: address(10)})
    ids = [await api.one(f"Person {n}") for n in (1, 2, 3, 9)]
    await api.reveal(ids, [EMAIL, SECOND], allow_unknown=True)
    clock.move(days=8)
    result = await found.report(report(9, 10))
    assert counts(result) == {"accepted": {"returned": 1}, "refused": {"already_returned": 1}}


async def test_records_that_became_one_get_one_return(old: Bounces) -> None:
    one, two = await old.api.one("Person 0"), await old.api.one("Person 1")
    batch = (await old.kit.all("SELECT id FROM core.import_batches"))[0]["id"]
    await old.report(report(0))
    await run_as(
        old.kit.urls.superuser,
        "INSERT INTO core.record_merges (loser_id, winner_id, entity, batch_id, loser_part,"  # noqa: S608
        f" winner_part, weak) VALUES ('{one}', '{two}', 'person', '{batch}', '{one}', '{two}',"
        " false)",
    )
    assert counts(await old.report(report(1))) == {"refused": {"already_returned": 1}}
    assert await old.returns() == [1]


async def test_the_same_file_is_one_report(old: Bounces) -> None:
    first = await old.send(report(0))
    again = await old.send(report(0))
    assert (first.status_code, again.status_code) == (202, 200)
    await old.work()
    last = await old.send(report(0))
    assert {first.json()["id"], again.json()["id"]} == {last.json()["id"]}
    await old.work()
    assert await old.returns() == [1]
    # A different account has its own report.
    assert (await old.send(report(0), **B)).json()["id"] != first.json()["id"]


async def test_the_same_file_at_the_same_time(old: Bounces) -> None:
    answers = await asyncio.gather(*(old.send(report(0)) for _ in range(5)))
    assert len({answer.json()["id"] for answer in answers}) == 1
    assert sorted(answer.status_code for answer in answers) == [200] * 4 + [202]


# The limits against abuse


async def test_a_new_account_waits_for_staff(new: Bounces) -> None:
    new.clock.move(days=6, hours=23)
    found = await new.report(report(0))
    assert (counts(found), found["credits"]) == ({"waiting": {"new_account": 1}}, 0)
    assert await new.returns() == []
    assert await new.status() == "Risky"


async def test_more_than_a_quarter_waits_for_staff(old: Bounces) -> None:
    # One of four is not above 25 percent. The next report counts together with the first one.
    assert counts(await old.report(report(0))) == {"accepted": {"returned": 1}}
    assert counts(await old.report(report(1))) == {"waiting": {"many_bounces": 1}}
    await old.buy(4, 5, 6, 7)
    assert counts(await old.report(report(4))) == {"waiting": {"many_bounces": 1}}


async def test_the_quarter_has_thirty_days(old: Bounces) -> None:
    await old.report(report(0))
    old.clock.move(days=31)
    await old.buy(4, 5, 6, 7)
    assert counts(await old.report(report(4))) == {"accepted": {"returned": 1}}


async def test_staff_approve_a_report(old: Bounces) -> None:
    found = await old.report(report(0, 1))
    assert counts(found) == {"waiting": {"many_bounces": 2}}
    listed = (await old.get("/v1/admin/bounces", **FINANCE)).json()
    assert [(row["id"], row["account_id"], row["waiting"], row["credits"]) for row in listed] == [
        (found["id"], "a", 2, 2)
    ]
    assert (await old.decide(found["id"], True)).status_code == 202
    assert (await old.decide(found["id"], True)).status_code == 409
    await old.work()
    assert counts(await old.read(found["id"])) == {"accepted": {"returned": 2}}
    assert await old.returns() == [1, 1]
    assert (await old.get("/v1/admin/bounces", **FINANCE)).json() == []
    assert (await old.decide(found["id"], False)).status_code == 409
    [row] = await old.kit.all("SELECT * FROM core.audit_log WHERE action LIKE 'bounce%'")
    assert (row["actor_id"], row["target"]) == ("staff-1", f"bounce_report:{found['id']}")


async def test_staff_refuse_a_report(old: Bounces) -> None:
    found = await old.report(report(0, 1))
    assert await old.status() == "Risky"
    await old.decide(found["id"], False)
    await old.work()
    assert counts(await old.read(found["id"])) == {"refused": {"staff_refused": 2}}
    assert await old.returns() == []
    # A report that staff do not believe says nothing about the record.
    assert await old.status() == "Deliverable"


async def test_only_these_staff_decide(old: Bounces) -> None:
    found = await old.report(report(0, 1))
    for who in ({"staff": "support"}, {"mfa": False}, {"sub": "user-1"}):
        assert (await old.decide(found["id"], True, **who)).status_code == 403
    assert (await old.decide(str(uuid.uuid4()), True)).status_code == 404
    assert (await old.api.post(f"/v1/admin/bounces/{found['id']}/decision", {})).status_code == 403


# The status of the record


async def test_two_accounts_make_an_address_undeliverable(old: Bounces) -> None:
    await old.check(0, "Deliverable")
    await old.report(report(0))
    assert await old.status() == "Risky"
    [stored] = await old.kit.all("SELECT * FROM core.email_checks")
    # The next export asks for a new check.
    assert (stored["status"], (old.clock.now - stored["checked_at"]).days) == ("Risky", 30)
    await old.report(report(0), **B)
    assert await old.status() == "Undeliverable"
    [stored] = await old.kit.all("SELECT * FROM core.email_checks")
    assert (stored["status"], stored["checked_at"]) == ("Undeliverable", old.clock.now)


async def test_one_account_or_one_user_is_not_two(old: Bounces) -> None:
    await old.report(report(0))
    await old.report(report(0) + "\n")
    assert await old.status() == "Risky"
    await old.report(report(0), acc="b")  # The same user in the other account.
    assert await old.status() == "Risky"


async def test_a_report_that_waits_does_not_make_an_address_undeliverable(old: Bounces) -> None:
    await old.report(report(0))
    waiting = await old.report(report(0, 1), **B)
    assert counts(waiting) == {"waiting": {"many_bounces": 2}}
    assert await old.status() == "Risky"
    await old.decide(waiting["id"], True)
    await old.work()
    assert await old.status() == "Undeliverable"


async def test_the_status_stays_after_a_new_import(old: Bounces) -> None:
    await old.report(report(0))
    await old.load()
    assert await old.status() == "Risky"
    assert await old.status(1) == "Deliverable"


async def test_an_undeliverable_address_does_not_become_risky(old: Bounces) -> None:
    await old.kit.load(
        GOOD | {"full_name": "Person 0", EMAIL: address(0), "primary_email_status": "invalid"},
        date="2027-01-01",
    )
    await old.report(report(0))
    assert await old.status() == "Undeliverable"


# Faults


async def test_a_busy_account_is_tried_again(old: Bounces, monkeypatch: pytest.MonkeyPatch) -> None:
    give_back, calls = credits.give_back, []

    async def busy(*args: Any) -> int:
        calls.append(args[1:])
        if len(calls) == 1:
            await give_back(*args)
            raise credits.Busy
        return await give_back(*args)

    monkeypatch.setattr(credits, "give_back", busy)
    monkeypatch.setattr(service, "BUSY_SECONDS", 0)
    assert counts(await old.report(report(0))) == {"accepted": {"returned": 1}}
    assert calls[0] == calls[1]
    assert await old.returns() == [1]


async def test_a_worker_that_stops_does_not_return_two_times(
    old: Bounces, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stop(*args: Any) -> None:
        raise RuntimeError

    answer = await old.send(report(0))
    with monkeypatch.context() as patch:
        patch.setattr(service, "_mark_records", stop)
        await old.work()
    assert (await old.read(answer.json()["id"]))["status"] == "processing"
    await run_as(old.kit.urls.superuser, "UPDATE core.jobs SET run_at = now()")
    await old.work()
    assert (await old.read(answer.json()["id"]))["status"] == "done"
    assert (await old.returns(), await old.status()) == ([1], "Risky")


async def test_a_report_that_failed_can_start_again(
    old: Bounces, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stop(*args: Any) -> None:
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(service, "_mark_records", stop)
        one = (await old.send(report(0))).json()["id"]
        for _ in range(5):
            await run_as(old.kit.urls.superuser, "UPDATE core.jobs SET run_at = now()")
            await old.work()
    found = await old.read(one)
    assert (found["status"], found["error"]) == ("failed", "internal_error")
    again = await old.report(report(0))
    assert (again["id"], again["status"], await old.returns()) == (one, "done", [1])


async def test_a_file_that_is_no_report_fails(old: Bounces) -> None:
    found = await old.report("name,code\nAsha,5.1.1\n")
    assert (found["status"], found["error"]) == ("failed", "no_address_column")
    assert "column" in found["message"]


async def test_the_limits_of_an_upload(old: Bounces, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (await old.send(b"x" * (2 * 1024 * 1024 + 1))).status_code == 413
    assert (await old.send(b"")).status_code == 422
    assert (await old.send(report(0), "exe")).status_code == 422
    assert (await old.send(report(0), role="billing")).status_code == 403
    monkeypatch.setattr(service, "OPEN_REPORTS", 1)
    assert (await old.send(report(0))).status_code == 202
    assert (await old.send(report(1))).status_code == 429
    await set_plan(old.kit, status="suspended")
    assert (await old.send(report(2))).status_code == 403


async def test_a_different_account_cannot_read_a_report(old: Bounces) -> None:
    found = await old.report(report(0))
    assert (await old.get(f"/v1/bounces/{found['id']}", **B)).status_code == 404
    # Staff who are a member of an account have only its rights here.
    staff = B | {"staff": "finance", "mfa": True}
    assert (await old.get(f"/v1/bounces/{found['id']}", **staff)).status_code == 404


async def test_a_customer_session_only_reads(old: Bounces) -> None:
    await old.report(report(0))
    member = AccessContext("user-1", "a", Role.owner, None, False)
    statements = (
        "INSERT INTO core.bounce_reports (account_id, user_id, file_hash, kind, created_at)"
        " VALUES ('a', 'user-1', '\\x00', 'csv', now())",
        "INSERT INTO core.bounce_items (report_id, account_id, line, bounced, state)"
        " SELECT id, 'a', 99, true, 'new' FROM core.bounce_reports",
    )
    for statement in statements:
        with pytest.raises(DBAPIError, match="row-level security"):
            async with old.kit.database.session(member) as session:
                await session.execute(text(statement))
    async with old.kit.database.session(member) as session:
        changed = await session.execute(
            text("UPDATE core.bounce_items SET state = 'new' RETURNING id")
        )
        assert changed.all() == []


async def test_the_database_refuses_a_second_return(
    old: Bounces, database_urls: DatabaseUrls
) -> None:
    await old.report(report(0))
    copy = (
        "INSERT INTO core.bounce_items (report_id, account_id, line, bounced, state, reason,"
        " record_id, charge_id, credits) SELECT report_id, account_id, 99, bounced, state,"
        " reason, record_id, charge_id, credits FROM core.bounce_items"
    )
    with pytest.raises(DBAPIError, match="bounce_items_one_return"):
        await run_as(database_urls.superuser, copy)


async def test_nothing_stores_or_logs_an_address(
    old: Bounces, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    waiting = await old.send(report(0, 1))
    everything = ""

    async def collect() -> None:
        nonlocal everything
        for table in ("bounce_reports", "bounce_items", "jobs", "audit_log", "credit_ledger"):
            rows = await old.kit.all(f"SELECT to_jsonb(t) AS row FROM core.{table} t")  # noqa: S608
            everything += json.dumps([row["row"] for row in rows])

    await collect()
    await old.work()
    await old.decide(waiting.json()["id"], True)
    await old.work()
    await collect()
    [stored] = await old.kit.all("SELECT file FROM core.bounce_reports")
    assert stored["file"] is None
    everything += "".join(map(JsonFormatter().format, caplog.records))
    everything += "".join(str(vars(item)) for item in caplog.records if "prooflead" in item.name)
    for number in (0, 1):
        assert address(number) not in everything
        assert address(number).encode().hex() not in everything


async def test_an_old_bounce_does_not_count_for_the_quarter(old: Bounces) -> None:
    old.clock.move(days=31)
    await old.buy(4, 5, 6, 7)
    # Three old bounces and one new one, with four new deliveries.
    found = await old.report(report(0, 1, 2, 4))
    assert counts(found) == {"accepted": {"returned": 1}, "refused": {"too_old": 3}}
