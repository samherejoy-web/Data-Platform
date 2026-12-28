"""The audit of a list, from the upload to the report, with the real database."""

import json
import uuid
from collections.abc import AsyncIterator, Iterable
from typing import Any

import httpx2
import pytest
import test_delivery
import test_load
from conftest import claims, run_as, sign
from sqlalchemy import text
from test_delivery import GOOD, Api, set_plan

from prooflead import worker
from prooflead.checks.email import Check, EmailChecks, Status, Wait
from prooflead.checks.mx import Provider
from prooflead.db import AccessContext, Role
from prooflead.jobs import WORKER
from prooflead.listaudit import report, service

kit = test_load.kit
api = test_delivery.api

B = {"acc": "b", "sub": "user-2"}


class Mail:
    """The mail servers of the domains."""

    def __init__(self) -> None:
        self.found: dict[str, Provider] = {}
        self.asked: list[str] = []

    async def peek(self, domain: str) -> Provider:
        self.asked.append(domain)
        return self.found.get(domain, Provider.google)


class Checks:
    def __init__(self) -> None:
        self.bad: set[str] = set()
        self.silent = False
        self.asked: list[str] = []
        self.forgotten: list[str] = []

    async def check_all(self, addresses: Iterable[str], seconds: float = 600) -> dict[str, Check]:
        now = service.utc_now()
        result = {}
        for one in addresses:
            self.asked.append(one)
            if self.silent:
                result[one] = Check(Status.unknown, None, now, Wait.outage)
            else:
                status = Status.undeliverable if one in self.bad else Status.deliverable
                result[one] = Check(status, now)
        return result

    async def forget(self, addresses: Iterable[str]) -> None:
        self.forgotten += addresses


class Audits:
    def __init__(self, api: Api) -> None:
        self.api, self.kit = api, api.kit
        self.mail, self.checks = Mail(), Checks()

    async def call(self, method: str, path: str, **options: Any) -> httpx2.Response:
        who = options.pop("who", {})
        headers = {"authorization": f"Bearer {sign(claims(**who))}"}
        url = f"/v1/list-audits{path}"
        return await self.api.http.request(method, url, headers=headers, **options)

    async def send(self, data: str | bytes, name: str = "list.csv", **who: Any) -> httpx2.Response:
        return await self.call("POST", "", params={"name": name}, content=data, who=who)

    async def work(self) -> None:
        queue = worker.make_audit_queue(self.kit.database, self.kit.cipher, self.mail, self.checks)
        while await queue.run_one():
            pass

    async def read(self, one: str, **who: Any) -> dict[str, Any]:
        answer = await self.call("GET", f"/{one}", who=who)
        assert answer.status_code == 200, answer.text
        result: dict[str, Any] = answer.json()
        return result

    async def upload(self, data: str | bytes, name: str = "list.csv", **who: Any) -> dict[str, Any]:
        answer = await self.send(data, name, **who)
        assert answer.status_code == 202, answer.text
        await self.work()
        return await self.read(answer.json()["id"], **who)

    async def start(self, audit: dict[str, Any], country: str | None = None, **who: Any) -> Any:
        # The user answers a question with its first choice, for example for "Country".
        columns = [
            {"position": one["position"], "key": key}
            for one in audit["columns"]
            if (key := one["suggested"] or next(iter(one["choices"]), None))
        ]
        body = {"columns": columns, "country": country}
        return await self.call("POST", f"/{audit['id']}/start", json=body, who=who)

    async def report(self, data: str, country: str | None = "India", **who: Any) -> dict[str, Any]:
        audit = await self.upload(data, **who)
        assert audit["status"] == "mapping", audit
        answer = await self.start(audit, country, **who)
        assert answer.status_code == 202, answer.text
        await self.work()
        done = await self.read(audit["id"], **who)
        assert done["status"] == "done", done
        result: dict[str, Any] = done["report"]
        return result


@pytest.fixture
async def audits(api: Api) -> AsyncIterator[Audits]:
    await run_as(api.kit.urls.superuser, "TRUNCATE core.list_audits, core.list_audit_uses")
    yield Audits(api)


def rows(count: int, start: int = 0) -> str:
    return "".join(f"p{n}@firm{n}.example\n" for n in range(start, start + count))


# The upload


async def test_the_columns_get_a_suggestion_and_an_unclear_column_gets_none(audits: Audits) -> None:
    found = await audits.upload(
        "Email;Name;Company;Phone\nasha@acme.example;Asha Rao;Acme;9812345678\n"
    )
    assert (found["status"], found["error"], found["report"]) == ("mapping", None, None)
    by_header = {one["header"]: one for one in found["columns"]}
    assert by_header["Email"]["suggested"] == "primary_email"
    assert by_header["Company"]["suggested"] == "company_name"
    assert by_header["Phone"]["suggested"] is None
    assert "mobile_phone" in by_header["Phone"]["choices"]
    # The answer has no value of the file.
    assert "asha" not in json.dumps(found).lower()


@pytest.mark.parametrize(
    ("data", "name", "code"),
    [
        (b"\x00\x01binary", "list.csv", "unreadable"),
        (b"not a workbook", "list.xlsx", "unreadable"),
        (b"Email\na@acme.example\n", "list.pdf", "unreadable"),
        (b"Email\n", "list.csv", "empty"),
        (b"asha@acme.example,Asha\nravi@acme.example,Ravi\n", "list.csv", "no_header"),
        (b"Email,Passport No\na@acme.example,X1\n", "list.csv", "sensitive"),
        (b"Email,Credit card number\na@acme.example,1\n", "list.csv", "sensitive"),
        (b"Email,Medical history\na@acme.example,1\n", "list.csv", "sensitive"),
        (b"Email\n" + b"a@acme.example\n" * 5001, "list.csv", "too_many_rows"),
    ],
)
async def test_a_bad_file_gives_a_message_and_uses_no_quota(
    audits: Audits, data: bytes, name: str, code: str
) -> None:
    found = await audits.upload(data, name)
    assert (found["status"], found["error"]) == ("failed", code)
    assert found["message"]
    assert await audits.kit.all("SELECT * FROM core.list_audit_uses") == []
    [row] = await audits.kit.all("SELECT file FROM core.list_audits")
    assert row["file"] is None


@pytest.mark.parametrize("header", ["Healthcare company", "Business card email", "Company name"])
def test_a_normal_header_is_not_sensitive(header: str) -> None:
    assert not report.is_sensitive(header)


async def test_the_upload_has_limits(audits: Audits, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("prooflead.listaudit.routes.MAX_FILE_BYTES", 10)
    assert (await audits.send("Email\n" + rows(3))).status_code == 413
    assert (await audits.send("")).status_code == 422
    for _ in range(service.OPEN_AUDITS):
        assert (await audits.send("Email\na")).status_code == 202
    assert (await audits.send("Email\na")).status_code == 429
    assert (await audits.send("Email\na", role="billing")).status_code == 403


async def test_the_start_needs_a_correct_mapping(audits: Audits) -> None:
    audit = await audits.upload("Email,Name\nasha@acme.example,Asha\n")

    async def fault(*columns: tuple[int, str], country: str | None = None) -> str:
        body = {
            "columns": [{"position": place, "key": key} for place, key in columns],
            "country": country,
        }
        answer = await audits.call("POST", f"/{audit['id']}/start", json=body)
        assert answer.status_code == 422, answer.text
        return str(answer.json()["error"]["code"])

    assert await fault((1, "full_name")) == "no_email_column"
    assert await fault((0, "primary_email"), (1, "primary_email")) == "bad_mapping"
    assert await fault((0, "primary_email"), (0, "full_name")) == "bad_mapping"
    assert await fault((9, "primary_email")) == "bad_mapping"
    assert await fault((0, "salary")) == "bad_mapping"
    assert await fault((0, "primary_email"), country="Nowhere") == "bad_country"
    assert (await audits.start(audit)).status_code == 202
    assert (await audits.start(audit)).status_code == 409


# The report


async def test_the_counts_of_the_addresses(audits: Audits) -> None:
    audits.mail.found = {"dead.example": Provider.none, "slow.example": Provider.unknown}
    found = await audits.report(
        "Email,Mobile phone,Country\n"
        "asha@acme.example,+919812345678,India\n"
        "ASHA@acme.example,9.19E+11,India\n"
        "info@acme.example,,India\n"
        "ravi@gmail.com,,India\n"
        "x@mailinator.com,,India\n"
        "a@dead.example,,India\n"
        "b@slow.example,,India\n"
        "not an address,,India\n"
        "test@test.com,,India\n"
        ",+919812345679,India\n"
    )
    assert found["rows"] == 10
    emails = found["emails"]
    assert (emails["given"], emails["missing"]) == (9, 1)
    assert (emails["bad_form"], emails["filler"], emails["duplicates"]) == (1, 1, 1)
    assert (emails["role"], emails["free"], emails["disposable"]) == (1, 1, 1)
    assert (emails["no_mail_server"], emails["server_unknown"]) == (1, 1)
    assert found["phones"] == {"given": 3, "bad_form": 0, "damaged": 1}


async def test_a_row_of_a_closed_market_has_only_the_simple_counts(audits: Audits) -> None:
    await audits.kit.load(GOOD)
    found = await audits.report(
        "Email,Title,Country,Company domain\n"
        "a@firma.example,Sales Manager,Germany,acme.example\n"
        "b@acme.example,Sales Manager,India,acme.example\n",
        country=None,
    )
    assert found["rows"] == 2
    assert found["closed_rows"] == 1
    assert audits.checks.asked == ["b@acme.example"]
    assert audits.mail.asked == ["acme.example"]


async def test_a_row_with_only_a_bad_address_keeps_its_own_market(audits: Audits) -> None:
    found = await audits.report(
        "Email,Title,Country,Company domain,Company country\n"
        "not an address,Sales Manager,Germany,acme.example,India\n",
        country=None,
    )
    assert found["closed_rows"] == 1


async def test_a_row_without_a_country_is_closed_until_the_user_gives_one(audits: Audits) -> None:
    data = "Email\nb@acme.example\n"
    assert (await audits.report(data, country=None))["closed_rows"] == 1
    assert (await audits.report(data, country="India"))["closed_rows"] == 0


async def test_a_small_sample_gives_no_estimate(audits: Audits) -> None:
    found = await audits.report("Email\n" + rows(49))
    assert found["sample"]["answered"] == 49
    assert (found["sample"]["estimate"], found["sample"]["reason"]) == (None, "too_small")


async def test_the_sample_gives_an_estimate_with_its_range(audits: Audits) -> None:
    audits.checks.bad = {f"p{n}@firm{n}.example" for n in range(0, 600, 4)}
    found = (await audits.report("Email\n" + rows(600)))["sample"]
    assert (found["population"], found["asked"], found["answered"]) == (600, 300, 300)
    assert len(set(audits.checks.asked)) == 300
    bad = found["estimate"]["undeliverable"]
    assert bad["low"] < 25 < bad["high"]
    assert bad["low"] <= bad["percent"] <= bad["high"]
    # The results of a list do not stay.
    assert sorted(audits.checks.forgotten) == sorted(audits.checks.asked)


async def test_a_check_without_answers_gives_no_estimate(audits: Audits) -> None:
    audits.checks.silent = True
    found = (await audits.report("Email\n" + rows(60)))["sample"]
    assert (found["answered"], found["estimate"], found["reason"]) == (0, None, "not_available")


def test_the_range_follows_the_size_of_the_sample() -> None:
    small, large = report.share(10, 50, 5000), report.share(60, 300, 5000)
    assert small.percent == large.percent == 20
    assert small.high - small.low > large.high - large.low
    # The Wilson interval for 60 of 300 is 15.9 to 24.9. The small list makes it narrower.
    assert (large.low, large.high) == pytest.approx((15.9, 24.7), abs=0.3)
    # All addresses were checked, so there is no error.
    full = report.share(15, 60, 60)
    assert (full.percent, full.low, full.high) == (25, 25, 25)
    # No fault in the sample does not mean no fault in the list.
    assert report.share(0, 100, 5000).high > 1


# The comparison with our records


def people(count: int) -> list[dict[str, str]]:
    """One good contact in each company."""
    return [
        GOOD
        | {
            "full_name": f"Person {n}",
            "primary_email": f"good{n}@firm{n}.example",
            "company_name": f"Firm {n}",
            "domain": f"firm{n}.example",
        }
        for n in range(count)
    ]


def damaged(count: int, title: str = "Sales Manager") -> str:
    """Rows of these companies with addresses that do not work."""
    lines = "".join(f"not an address,{title},firm{n}.example\n" for n in range(count))
    return "Email,Title,Company domain\n" + lines


async def test_the_report_counts_the_better_contacts_of_the_same_role(audits: Audits) -> None:
    await audits.kit.load(*people(12))
    found = (await audits.report(damaged(60)))["replacements"]
    assert found["compared"] == 60
    assert found["companies"] == {"count": 12, "under_five": False}
    assert found["replaceable"] == {"count": 12, "under_five": False}
    other = (await audits.report(damaged(60, "Finance Director")))["replacements"]
    assert other["companies"]["count"] == 12
    assert other["replaceable"] == {"count": 0, "under_five": False}


async def test_a_good_row_has_no_replacement(audits: Audits) -> None:
    await audits.kit.load(*people(12))
    lines = "".join(f"p{n}@firm{n}.example,Sales Manager\n" for n in range(60))
    found = (await audits.report("Email,Title\n" + lines))["replacements"]
    assert found["companies"]["count"] == 12
    assert found["replaceable"]["count"] == 0


async def test_a_suppressed_person_is_no_replacement(audits: Audits) -> None:
    await audits.kit.load(*people(12))
    body = {"keys": [{"kind": "domain", "value": f"firm{n}.example"} for n in range(6)]}
    answer = await audits.api.post("/v1/suppression", body, role="owner")
    assert answer.is_success, answer.text
    found = (await audits.report(damaged(60)))["replacements"]
    assert found["companies"]["count"] == 6
    assert found["replaceable"]["count"] == 6


async def test_a_small_count_and_a_small_list_tell_nothing_about_a_person(audits: Audits) -> None:
    await audits.kit.load(*people(3))
    found = (await audits.report(damaged(60)))["replacements"]
    assert found["replaceable"] == {"count": None, "under_five": True}
    assert (await audits.report(damaged(49)))["replacements"] is None


# Limits, isolation and removal


async def test_an_account_has_a_limit_of_audits(audits: Audits) -> None:
    for number in range(service.FREE_AUDITS):
        await audits.report("Email\n" + rows(2, number))
    audit = await audits.upload("Email\n" + rows(2, 50))
    answer = await audits.start(audit)
    assert (answer.status_code, answer.json()["error"]["code"]) == (429, "audit_limit")
    await set_plan(audits.kit)
    assert (await audits.start(audit)).status_code == 202


async def test_many_accounts_cannot_use_the_same_file(audits: Audits) -> None:
    data = "Email\n" + rows(3)
    for number in range(service.FILE_ACCOUNTS):
        await audits.report(data, acc=f"free-{number}")
    audit = await audits.upload(data)
    answer = await audits.start(audit)
    assert (answer.status_code, answer.json()["error"]["code"]) == (429, "file_limit")


async def test_an_audit_belongs_to_one_account(audits: Audits) -> None:
    audit = await audits.upload("Email\n" + rows(2))
    assert (await audits.call("GET", f"/{audit['id']}", who=B)).status_code == 404
    assert (await audits.start(audit, **B)).status_code == 404
    assert (await audits.call("DELETE", f"/{audit['id']}", who=B)).status_code == 404
    assert (await audits.call("GET", "", who=B)).json() == []
    [mine] = (await audits.call("GET", "")).json()
    assert (mine["id"], mine["status"]) == (audit["id"], "mapping")
    ctx = AccessContext("user-2", "b", Role.owner, None, False)
    async with audits.kit.database.session(ctx) as session:
        found = await session.scalars(text("SELECT id FROM core.list_audits"))
        assert found.all() == []


async def test_a_list_does_not_become_a_part_of_our_records(audits: Audits) -> None:
    tables = ("people", "companies", "record_keys", "email_checks", "mail_domains", "index_queue")

    async def sizes() -> list[int]:
        return [
            (await audits.kit.all(f"SELECT count(*) AS n FROM core.{one}"))[0]["n"]  # noqa: S608
            for one in tables
        ]

    before = await sizes()
    await audits.report("Email,Name\nasha@acme.example,Asha Rao\n")
    assert await sizes() == before
    [row] = await audits.kit.all("SELECT to_jsonb(a) AS row, file FROM core.list_audits a")
    assert row["file"] is None
    assert "asha" not in json.dumps(row["row"]).lower()


async def test_the_stored_file_is_encrypted(audits: Audits) -> None:
    await audits.upload("Email\nasha@acme.example\n")
    [row] = await audits.kit.all("SELECT file FROM core.list_audits")
    assert b"asha" not in bytes(row["file"])


async def test_a_deleted_audit_leaves_only_an_audit_row(audits: Audits) -> None:
    audit = await audits.upload("Email\n" + rows(2))
    assert (await audits.call("DELETE", f"/{audit['id']}")).status_code == 204
    assert await audits.kit.all("SELECT * FROM core.list_audits") == []
    assert (await audits.call("GET", f"/{audit['id']}")).status_code == 404
    [entry] = await audits.kit.all(
        "SELECT * FROM core.audit_log WHERE action = 'list_audit.delete'"
    )
    assert (entry["target"], entry["actor_id"]) == (f"list_audit:{audit['id']}", "user-1")


async def test_a_delete_during_the_work_wins(audits: Audits) -> None:
    audit = await audits.upload("Email\n" + rows(2))
    assert (await audits.start(audit)).status_code == 202
    assert (await audits.call("DELETE", f"/{audit['id']}")).status_code == 204
    await audits.work()
    assert await audits.kit.all("SELECT * FROM core.list_audits") == []


async def test_an_old_audit_goes_away(audits: Audits) -> None:
    await audits.upload("Email\n" + rows(2))
    await service.remove_old(audits.kit.database)
    assert len(await audits.kit.all("SELECT * FROM core.list_audits")) == 1
    await run_as(
        audits.kit.urls.superuser,
        "UPDATE core.list_audits SET created_at = now() - interval '7 days 1 minute'",
    )
    await service.remove_old(audits.kit.database)
    assert await audits.kit.all("SELECT * FROM core.list_audits") == []


async def test_a_fault_of_the_server_gives_the_quota_back(audits: Audits) -> None:
    audit = await audits.upload("Email\n" + rows(2))
    await audits.start(audit)
    await service.fail(audits.kit.database, uuid.UUID(audit["id"]), "internal_error")
    assert (await audits.read(audit["id"]))["error"] == "internal_error"
    assert await audits.kit.all("SELECT * FROM core.list_audit_uses") == []


async def test_the_results_of_a_list_have_their_own_hashes(audits: Audits) -> None:
    """So a list never changes the status of a record with the same address."""

    def digest(kind: str) -> bytes:
        checks = EmailChecks(audits.kit.database, audits.kit.cipher, None, kind=kind)  # type: ignore[arg-type]
        return checks._digest("Asha@acme.example")

    assert digest("email") != digest("list_email")
    checks = EmailChecks(audits.kit.database, audits.kit.cipher, None, kind="list_email")  # type: ignore[arg-type]
    async with audits.kit.database.session(WORKER) as session:
        for kind in ("email", "list_email"):
            await session.execute(
                text(
                    "INSERT INTO core.email_checks (digest, status, checked_at)"
                    " VALUES (:digest, 'Risky', now())"
                ),
                {"digest": digest(kind)},
            )
    await checks.forget(["asha@acme.example"])
    assert [row["digest"] for row in await audits.kit.all("SELECT * FROM core.email_checks")] == [
        digest("email")
    ]
