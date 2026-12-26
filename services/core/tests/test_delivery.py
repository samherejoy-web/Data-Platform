"""Price and reveal with the real database. There is no search server here."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx2
import pytest
import test_credits
import test_load
from conftest import DatabaseUrls, claims, run_as, sign
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_credits import FREE, Clock
from test_load import ASHA, Kit

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.credits import service as credits
from prooflead.db import AccessContext, Role
from prooflead.delivery import service as delivery
from prooflead.fields.models import Entity
from prooflead.jobs import WORKER
from prooflead.logging import configure_logging
from prooflead.rates.models import DEFAULT_CARD
from prooflead.search import service as search

kit = test_load.kit
clock = test_credits.clock

EMAIL = "primary_email"
SECOND = "secondary_email"
MOBILE = "mobile_phone"
WORK = "work_phone"
GOOD = ASHA | {"primary_email_status": "valid"}
RAVI = {
    "full_name": "Ravi Nair",
    "title": "CTO",
    "city": "Kochi",
    "country": "India",
    EMAIL: "ravi@beta.example",
    "primary_email_status": "valid",
    MOBILE: "+919812345678",
    WORK: "+912226543210",
    "company_name": "Beta Ltd",
    "domain": "beta.example",
    "company_country": "India",
}


class Api:
    def __init__(self, app: FastAPI, kit: Kit) -> None:
        self.app, self.kit = app, kit
        self.http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url="http://core")

    async def post(self, path: str, body: Any, **who: Any) -> httpx2.Response:
        headers = {"authorization": f"Bearer {sign(claims(**who))}"}
        return await self.http.post(path, json=body, headers=headers)

    def body(self, ids: Any, fields: Any = (EMAIL,), **more: Any) -> dict[str, Any]:
        ids = [str(one) for one in (ids if isinstance(ids, list) else [ids])]
        base = {"entity": "person", "ids": ids, "fields": list(fields), "key": uuid.uuid4().hex}
        return base | more

    async def reveal(self, ids: Any, fields: Any = (EMAIL,), **more: Any) -> dict[str, Any]:
        answer = await self.post("/v1/reveal", self.body(ids, fields, **more))
        assert answer.status_code == 200, answer.text
        result: dict[str, Any] = answer.json()
        return result

    async def price(self, ids: Any, fields: Any = (EMAIL,), **more: Any) -> dict[str, Any]:
        answer = await self.post("/v1/price", self.body(ids, fields, **more))
        assert answer.status_code == 200, answer.text
        result: dict[str, Any] = answer.json()
        return result

    async def fault(self, body: Any, path: str = "/v1/reveal", **who: Any) -> tuple[int, str]:
        answer = await self.post(path, body, **who)
        assert answer.is_error, answer.text
        return answer.status_code, answer.json()["error"]["code"]

    async def ids(self, name: str | None = None) -> list[str]:
        return [str(p["id"]) for p in await self.kit.people() if name in (None, p["full_name"])]

    async def one(self, name: str = "Asha Rao") -> str:
        [found] = await self.ids(name)
        return found

    async def charges(self) -> list[int]:
        rows = await self.kit.all(
            "SELECT credits FROM core.credit_ledger WHERE kind = 'charge' ORDER BY id"
        )
        return [-row["credits"] for row in rows]


@pytest.fixture
async def api(
    kit: Kit, database_urls: DatabaseUrls, make_settings: Callable[..., Settings]
) -> AsyncIterator[Api]:
    app = create_app(
        make_settings(
            database_url=database_urls.app,
            data_keys=f"1:{bytes(range(32)).hex()}",
            hash_key="0" * 64,
        )
    )
    found = Api(app, kit)
    yield found
    await found.http.aclose()
    await app.state.database.dispose()


async def set_plan(kit: Kit, plan: str = "starter", status: str = "approved") -> None:
    await run_as(
        kit.urls.superuser,
        "INSERT INTO core.account_settings (account_id, plan, status)"  # noqa: S608
        f" VALUES ('a', '{plan}', '{status}') ON CONFLICT (account_id)"
        " DO UPDATE SET plan = excluded.plan, status = excluded.status",
    )


@pytest.fixture
async def paid(api: Api) -> Api:
    """An account with a plan that has phone numbers."""
    await set_plan(api.kit)
    return api


async def set_card(kit: Kit, **changes: Any) -> None:
    card = json.dumps(DEFAULT_CARD.stored() | changes)
    async with kit.database.session(WORKER) as session:
        await session.execute(
            text(
                "INSERT INTO core.rate_versions (card, created_by, reason)"
                " VALUES (CAST(:card AS jsonb), 'staff-1', 'A test card')"
            ),
            {"card": card},
        )


async def change(kit: Kit, record: str, table: str = "people", **values: Any) -> None:
    """Changes contact values, and other values in `attributes`. None removes a contact value."""
    async with kit.database.session(WORKER) as session:
        sealed = await session.scalar(
            text(f"SELECT contacts FROM core.{table} WHERE id = :id"),  # noqa: S608
            {"id": record},
        )
        contacts = json.loads(kit.cipher.open(sealed)) if sealed else {}
        other = {}
        for key, value in values.items():
            if key.endswith(("_email", "_phone")):
                contacts[key] = value
            else:
                other[key] = value
        contacts = {key: value for key, value in contacts.items() if value is not None}
        await session.execute(
            text(
                f"UPDATE core.{table} SET contacts = :contacts,"  # noqa: S608
                " attributes = attributes || CAST(:other AS jsonb) WHERE id = :id"
            ),
            {
                "contacts": kit.cipher.seal(json.dumps(contacts)),
                "other": json.dumps(other),
                "id": record,
            },
        )


# A reveal


async def test_a_reveal_gives_the_value_and_takes_one_credit(api: Api) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    found = await api.reveal(asha)
    assert (found["charged"], found["balance"]) == (1, FREE - 1)
    [row] = found["rows"]
    assert (row["id"], row["requested_ids"], row["credits"]) == (asha, [asha], 1)
    assert row["reasons"] == {EMAIL: "charged"}
    assert row["contacts"][EMAIL]["value"] == "asha.rao@acme.example"
    assert row["contacts"][EMAIL]["status"] == "Deliverable"
    assert await api.charges() == [1]
    [stored] = await api.kit.all("SELECT * FROM core.deliveries")
    assert (stored["account_id"], str(stored["record_id"])) == ("a", asha)
    [part] = stored["paid"]
    assert (part["kind"], part["credits"], part["user"]) == ("email", 1, "user-1")
    assert part["fields"] == [EMAIL]


async def test_no_stored_row_has_a_contact_value(paid: Api) -> None:
    await paid.kit.load(RAVI)
    await paid.reveal(await paid.one("Ravi Nair"), [EMAIL, MOBILE])
    everything = ""
    for table in ("deliveries", "reveals", "credit_ledger", "audit_log"):
        rows = await paid.kit.all(f"SELECT to_jsonb(t) AS row FROM core.{table} t")  # noqa: S608
        everything += json.dumps([row["row"] for row in rows])
    assert "9812345678" not in everything
    assert "ravi@" not in everything


async def test_the_same_record_is_free_for_twelve_months(api: Api, clock: Clock) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    assert (await api.reveal(asha))["charged"] == 1
    clock.move(days=364)
    again = await api.reveal(asha)
    assert (again["charged"], again["rows"][0]["reasons"]) == (0, {EMAIL: "paid_before"})
    assert again["rows"][0]["contacts"][EMAIL]["value"] == "asha.rao@acme.example"
    # A free repeat does not start the time again.
    clock.move(days=2)
    assert (await api.reveal(asha))["charged"] == 1
    assert (await api.reveal(asha))["charged"] == 0
    assert await api.charges() == [1, 1]


async def test_the_rate_card_sets_the_free_time_and_the_plan_prices(paid: Api) -> None:
    await paid.kit.load(RAVI)
    ravi = await paid.one("Ravi Nair")
    await set_card(
        paid.kit,
        repeat_free_months=0,
        plans={"starter": {"mobile_phone": 3}, "growth": {"mobile_phone": 1}},
    )
    assert (await paid.reveal(ravi, [EMAIL, MOBILE]))["charged"] == 4
    assert (await paid.reveal(ravi, [EMAIL, MOBILE]))["charged"] == 4
    # The largest value of a card is not an error.
    await set_card(paid.kit, repeat_free_months=100_000)
    assert (await paid.reveal(ravi, [EMAIL, MOBILE]))["charged"] == 0


async def test_a_price_of_zero_makes_a_delivery_and_no_charge(api: Api) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    await set_card(api.kit, email_record=0)
    assert (await api.reveal(asha))["charged"] == 0
    assert await api.charges() == []
    await set_card(api.kit)
    assert (await api.reveal(asha))["charged"] == 0


async def test_a_new_phone_on_an_earlier_record_costs_only_the_phone(paid: Api) -> None:
    await paid.kit.load(RAVI)
    ravi = await paid.one("Ravi Nair")
    assert (await paid.reveal(ravi))["charged"] == 1
    assert (await paid.reveal(ravi, [EMAIL, MOBILE]))["charged"] == 5
    found = await paid.reveal(ravi, [EMAIL, MOBILE, WORK])
    assert found["charged"] == 2
    assert found["rows"][0]["reasons"] == {
        EMAIL: "paid_before",
        MOBILE: "paid_before",
        WORK: "charged",
    }
    assert (await paid.reveal(ravi, [EMAIL, MOBILE, WORK]))["charged"] == 0


async def test_only_a_changed_value_is_new(paid: Api) -> None:
    await paid.kit.load(RAVI)
    ravi = await paid.one("Ravi Nair")
    fields = [EMAIL, MOBILE, WORK]
    assert (await paid.reveal(ravi, fields))["charged"] == 8
    await change(paid.kit, ravi, mobile_phone="+919812345670")
    assert (await paid.reveal(ravi, fields))["charged"] == 5
    await change(paid.kit, ravi, primary_email="Ravi@Beta.example")
    assert (await paid.reveal(ravi, fields))["charged"] == 0
    await change(paid.kit, ravi, primary_email="ravi.nair@beta.example")
    assert (await paid.reveal(ravi, fields))["charged"] == 1
    # The numbers changed their places, so there is no new number.
    await change(paid.kit, ravi, work_phone="+919812345678")
    assert (await paid.reveal(ravi, fields))["charged"] == 0


async def test_the_email_price_is_for_all_emails_of_the_record(api: Api) -> None:
    await api.kit.load(GOOD | {SECOND: "asha@home.example"})
    asha = await api.one()
    assert (await api.reveal(asha))["charged"] == 1
    await change(api.kit, asha, third_email="a.rao@home.example")
    second = await api.reveal(asha, [EMAIL, SECOND], allow_unknown=True)
    assert (second["charged"], len(second["rows"][0]["contacts"])) == (0, 2)
    # This address came after the payment.
    third = await api.reveal(asha, [EMAIL, "third_email"], allow_unknown=True)
    assert third["charged"] == 1
    assert third["rows"][0]["reasons"] == {EMAIL: "paid_before", "third_email": "charged"}


async def test_one_number_in_two_fields_costs_one_time(paid: Api) -> None:
    await paid.kit.load(RAVI | {WORK: RAVI[MOBILE]})
    found = await paid.reveal(await paid.one("Ravi Nair"), [WORK, MOBILE])
    assert (found["charged"], len(found["rows"][0]["contacts"])) == (5, 2)


async def test_a_mobile_field_with_a_fixed_line_has_the_lower_price(paid: Api) -> None:
    await paid.kit.load(RAVI | {MOBILE: RAVI[WORK], WORK: ""})
    assert (await paid.reveal(await paid.one("Ravi Nair"), [MOBILE]))["charged"] == 2


async def test_the_number_shows_its_flags(paid: Api) -> None:
    await paid.kit.load(RAVI | {"mobile_phone_do_not_call": "yes"})
    ravi = await paid.one("Ravi Nair")
    await change(paid.kit, ravi, home_phone=RAVI[MOBILE], mobile_phone_extension="77")
    # The extension comes with its number.
    found = await paid.reveal(ravi, ["mobile_phone_extension", WORK, "home_phone"])
    contacts = found["rows"][0]["contacts"]
    assert contacts[MOBILE]["value"] == RAVI[MOBILE]
    assert contacts[MOBILE]["extension"] == "77"
    assert contacts[MOBILE]["line_type"] == "mobile"
    # The flag is for the number, in each field.
    flags = {key: contact["do_not_call"] for key, contact in contacts.items()}
    assert flags == {MOBILE: True, WORK: False, "home_phone": True}
    assert found["charged"] == 7


# The status of an email


async def test_an_undeliverable_email_is_skipped(api: Api) -> None:
    await api.kit.load(ASHA | {"primary_email_status": "bounced"})
    asha = await api.one()
    for allow in (False, True):
        found = await api.reveal(asha, allow_unknown=allow)
        assert (found["charged"], found["rows"][0]["contacts"]) == (0, {})
        assert found["rows"][0]["reasons"] == {EMAIL: "undeliverable"}
    assert await api.kit.all("SELECT * FROM core.deliveries") == []


async def test_an_unknown_email_needs_a_selection(api: Api) -> None:
    await api.kit.load(ASHA)
    asha = await api.one()
    found = await api.reveal(asha)
    assert (found["charged"], found["rows"][0]["reasons"]) == (0, {EMAIL: "unknown"})
    assert (await api.reveal(asha, allow_unknown=True))["charged"] == 1


async def test_a_catch_all_email_needs_a_selection(api: Api) -> None:
    await api.kit.load(GOOD, RAVI | {"primary_email_status": "Catch-All"})
    asha = await api.one()
    await change(api.kit, asha, primary_email_catch_all=True)
    both = [asha, await api.one("Ravi Nair")]
    found = await api.reveal(both)
    assert [row["reasons"][EMAIL] for row in found["rows"]] == ["catch_all"] * 2
    assert found["charged"] == 0
    assert (await api.reveal(both, allow_unknown=True))["charged"] == 2


# Companies


async def test_the_company_price_rounds_up(paid: Api) -> None:
    await paid.kit.load(
        *(RAVI | {"company_name": f"Firm {n}", "domain": f"firm{n}.example"} for n in range(7))
    )
    firms = [str(row["id"]) for row in await paid.kit.companies()]
    assert len(firms) == 7
    for number, firm in enumerate(firms[:6]):
        await change(paid.kit, firm, "companies", company_phone=f"+91222654321{number}")
    options = {"entity": "company", "fields": ["company_phone"]}
    assert (await paid.price(firms, **options))["credits"] == 2
    found = await paid.reveal(firms, **options)
    assert found["charged"] == 2
    # The last company has no phone number, so it is not a delivery.
    assert [row["reasons"]["company_phone"] for row in found["rows"]] == ["charged"] * 6 + ["empty"]
    assert (await paid.reveal(firms, **options))["charged"] == 0


async def test_the_phone_of_the_company_of_a_person(paid: Api) -> None:
    await paid.kit.load(RAVI, RAVI | {"full_name": "Meera Das", EMAIL: "meera@beta.example",
                                      MOBILE: "", WORK: ""})  # fmt: skip
    [firm] = await paid.kit.companies()
    await change(paid.kit, str(firm["id"]), "companies", company_phone="+912226543211")
    found = await paid.reveal(await paid.ids(), [EMAIL, "company_phone"])
    # Two emails, and one company for both.
    assert found["charged"] == 3
    values = [row["contacts"]["company_phone"]["value"] for row in found["rows"]]
    assert values == ["+912226543211"] * 2
    options = {"entity": "company", "fields": ["company_phone"]}
    assert (await paid.reveal(str(firm["id"]), **options))["charged"] == 0


# Rights and limits


async def test_the_free_plan_gets_no_phone(api: Api) -> None:
    await api.kit.load(RAVI)
    ravi = await api.one("Ravi Nair")
    fields = (MOBILE, "mobile_phone_extension", "company_phone")
    for path in ("/v1/reveal", "/v1/price"):
        answer = await api.post(path, api.body(ravi, [EMAIL, *fields]))
        assert answer.status_code == 422
        assert sorted(answer.json()["error"]["fields"]) == ["fields.1", "fields.2", "fields.3"]
    assert await api.charges() == []


async def test_a_field_that_the_account_cannot_reveal(paid: Api) -> None:
    await run_as(
        paid.kit.urls.superuser,
        "UPDATE core.field_defs SET min_plan = 'growth' WHERE key = 'mobile_phone'",
        "UPDATE core.field_defs SET visible = false WHERE key = 'work_phone'",
    )
    ids = [str(uuid.uuid4())]
    for key in (MOBILE, "mobile_phone_extension", WORK, "nope", "title"):
        answer = await paid.post("/v1/reveal", paid.body(ids, [EMAIL, key]))
        assert answer.status_code == 422, key
        assert list(answer.json()["error"]["fields"]) == ["fields.1"]
    await set_plan(paid.kit, "growth")
    assert (await paid.reveal(ids, [MOBILE]))["rows"] == []


@pytest.mark.parametrize(
    "changes",
    [
        {"ids": []},
        {"ids": [str(uuid.uuid4()) for _ in range(101)]},
        {"fields": []},
        {"key": ""},
        {"entity": "other"},
        {"more": 1},
    ],
)
async def test_a_bad_request_is_refused(api: Api, changes: dict[str, Any]) -> None:
    body = api.body(str(uuid.uuid4())) | changes
    assert await api.fault(body) == (422, "invalid_request")


async def test_who_can_reveal(api: Api) -> None:
    body = api.body(str(uuid.uuid4()))
    for path in ("/v1/reveal", "/v1/price"):
        assert (await api.http.post(path, json=body)).status_code == 401
        assert await api.fault(body, path, role="billing") == (403, "forbidden")
        assert await api.fault(body, path, acc=None, role=None) == (403, "forbidden")
    for role in ("owner", "admin", "member"):
        answer = await api.post("/v1/reveal", api.body(str(uuid.uuid4())), role=role)
        assert answer.status_code == 200


async def test_a_suspended_account_cannot_reveal(api: Api) -> None:
    await api.kit.load(GOOD)
    body = api.body(await api.one())
    assert (await api.post("/v1/reveal", body)).status_code == 200
    await set_plan(api.kit, "free", "suspended")
    # Also not the answer of an earlier request.
    assert await api.fault(body) == (403, "account_suspended")
    assert await api.fault(api.body(await api.one())) == (403, "account_suspended")
    assert await api.fault(body, "/v1/price") == (403, "account_suspended")


async def test_a_member_with_a_limit(paid: Api) -> None:
    await paid.kit.load(RAVI)
    await run_as(
        paid.kit.urls.superuser,
        "INSERT INTO core.credit_limits (account_id, user_id, credits, updated_by)"
        " VALUES ('a', 'user-1', 5, 'owner-1')",
    )
    ravi = await paid.one("Ravi Nair")
    assert await paid.fault(paid.body(ravi, [EMAIL, MOBILE])) == (403, "member_limit")
    assert await paid.kit.all("SELECT * FROM core.deliveries") == []
    assert (await paid.reveal(ravi, [MOBILE]))["charged"] == 5
    assert await paid.fault(paid.body(ravi)) == (403, "member_limit")


async def test_all_or_nothing_without_enough_credits(paid: Api) -> None:
    await set_card(paid.kit, email_record=20)
    await paid.kit.load(GOOD, RAVI)
    ids = await paid.ids()
    body = paid.body(ids)
    assert await paid.fault(body) == (402, "not_enough_credits")
    assert await paid.kit.all("SELECT * FROM core.deliveries") == []
    # The key is free again after a refusal.
    assert (await paid.reveal(ids[0], key=body["key"]))["charged"] == 20


# Keys and parallel requests


async def test_the_same_key_gives_the_same_answer(api: Api) -> None:
    await api.kit.load(GOOD, RAVI)
    ids = await api.ids()
    body = api.body(ids[0])
    first = await api.post("/v1/reveal", body)
    await api.reveal(ids[1])
    again = await api.post("/v1/reveal", body)
    assert (first.status_code, again.json()) == (200, first.json())
    assert await api.charges() == [1, 1]
    assert await api.fault(body | {"ids": ids}) == (409, "key_reused")
    assert await api.fault(body, sub="user-2") == (409, "key_reused")
    # The keys of two accounts are independent.
    assert (await api.post("/v1/reveal", body, acc="b")).json()["charged"] == 1


async def test_an_old_answer_gives_no_new_value(api: Api) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    body = api.body(asha)
    await api.post("/v1/reveal", body)
    await change(api.kit, asha, primary_email="new.address@acme.example")
    again = (await api.post("/v1/reveal", body)).json()
    assert (again["charged"], again["rows"][0]["contacts"]) == (1, {})


async def test_parallel_reveals_of_one_record_charge_one_time(api: Api) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    found = await asyncio.gather(*(api.reveal(asha) for _ in range(8)))
    assert sorted(one["charged"] for one in found) == [0] * 7 + [1]
    assert {one["rows"][0]["contacts"][EMAIL]["value"] for one in found} == {ASHA[EMAIL]}
    assert await api.charges() == [1]


async def test_parallel_requests_with_one_key(api: Api) -> None:
    await api.kit.load(GOOD)
    body = api.body(await api.one())
    found = await asyncio.gather(*(api.post("/v1/reveal", body) for _ in range(8)))
    assert {one.text for one in found} == {found[0].text}
    assert found[0].json()["charged"] == 1
    assert await api.charges() == [1]


async def test_a_fault_after_the_charge_takes_no_credit(
    api: Api, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    configure_logging()  # It writes to the output of this test now.

    async def broken(*args: Any, **values: Any) -> Any:
        assert await api.charges() == []  # This session does not see the open transaction.
        raise ConnectionError("asha.rao@acme.example")

    with monkeypatch.context() as patch:
        patch.setattr(delivery, "save_deliveries", broken)
        answer = await api.post("/v1/reveal", api.body(asha))
    assert answer.status_code == 500
    assert await api.charges() == []
    await api.reveal(asha)
    output = capsys.readouterr().out
    assert '"reveal"' in output
    assert "asha.rao" not in output + answer.text


# Records that change


async def test_a_removed_record_costs_nothing(api: Api) -> None:
    await api.kit.load(GOOD)
    batch = await api.kit.load(RAVI)
    ids = await api.ids()
    body = api.body(ids)
    assert (await api.price(ids))["credits"] == 2
    await api.kit.undo(batch)
    asha = await api.one()
    for _ in range(2):
        found = (await api.post("/v1/reveal", body)).json()
        assert (found["charged"], [row["id"] for row in found["rows"]]) == (1, [asha])
    unknown = await api.reveal(str(uuid.uuid4()))
    assert (unknown["rows"], unknown["charged"]) == ([], 0)


async def test_the_shared_check_stops_a_suppressed_record(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    body = api.body(asha)
    await api.post("/v1/reveal", body)

    async def nothing(*args: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(search, "visible", nothing)
    # Also in the answer of an earlier request.
    assert (await api.post("/v1/reveal", body)).json()["rows"] == []
    assert (await api.reveal(asha))["rows"] == []


async def test_a_merged_record_gives_the_record_that_stays(api: Api) -> None:
    linked = {"full_name": "Asha Rao", "person_linkedin_url": f"{test_load.PROFILE}asha-rao"}
    await api.kit.load(GOOD, linked | {SECOND: "asha@home.example"})
    before = await api.ids()
    assert len(before) == 2
    first = [
        (await api.reveal(one, [EMAIL, SECOND], allow_unknown=True))["charged"] for one in before
    ]
    assert first == [1, 1]
    await api.kit.load(GOOD | linked)
    root = await api.one()
    found = await api.reveal(before, [EMAIL, SECOND], allow_unknown=True)
    # The account paid for both parts before the merge.
    assert found["charged"] == 0
    [row] = found["rows"]
    assert (row["id"], sorted(row["requested_ids"])) == (root, sorted(before))
    assert len(row["contacts"]) == 2


async def test_an_id_two_times_costs_one_time(api: Api) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    found = await api.reveal([asha, asha])
    assert (found["charged"], len(found["rows"])) == (1, 1)


# The price


async def test_a_price_takes_nothing(paid: Api) -> None:
    await paid.kit.load(GOOD, RAVI, RAVI | {"full_name": "Meera Das", EMAIL: "meera@beta.example",
                                            "primary_email_status": "bounced", MOBILE: "",
                                            WORK: ""})  # fmt: skip
    ids = await paid.ids()
    fields = [EMAIL, MOBILE, "title"]
    found = await paid.price(ids, fields)
    assert found["credits"] == 7
    assert [row["reasons"] for row in found["rows"]] == [
        {EMAIL: "charged", MOBILE: "empty"},
        {EMAIL: "undeliverable", MOBILE: "empty"},
        {EMAIL: "charged", MOBILE: "charged"},
    ]
    assert "@" not in json.dumps(found)
    for table in ("credit_ledger", "deliveries", "reveals"):
        assert await paid.kit.all(f"SELECT * FROM core.{table}") == []  # noqa: S608
    assert (await paid.reveal(ids, [EMAIL, MOBILE]))["charged"] == 7
    assert (await paid.price(ids, fields))["credits"] == 0


async def test_groups_of_companies_have_one_price(paid: Api) -> None:
    """An export can price its records in groups."""
    await paid.kit.load(
        *(RAVI | {"company_name": f"Firm {n}", "domain": f"firm{n}.example"} for n in range(7))
    )
    firms = [row["id"] for row in await paid.kit.companies()]
    async with paid.kit.database.session(AccessContext("u", "a", None, None, False)) as session:
        fields = await delivery.chosen_fields(session, "a", Entity.company, ["company_name"])
        total = done = 0
        for group in (firms[:3], firms[3:]):
            records = await delivery.read_records(session, paid.kit.cipher, Entity.company, group)
            priced = await delivery.price_records(
                session, "a", records, fields, DEFAULT_CARD, companies_before=done
            )
            total += sum(item.credits for item in priced)
            done += sum(item.companies for item in priced)
    assert (total, done) == (2, 7)


# Row security


async def test_the_rights_for_records_end_after_the_read(api: Api) -> None:
    await api.kit.load(GOOD)
    asha = uuid.UUID(await api.one())
    ctx = AccessContext("user-1", "a", Role.member, None, False)
    count = text("SELECT count(*) FROM core.people")
    async with api.kit.database.session(ctx) as session:
        [record] = await delivery.read_records(session, api.kit.cipher, Entity.person, [asha])
        assert await session.scalar(count) == 0
        assert "asha.rao" not in repr(record)
    async with api.kit.database.session(WORKER) as session:
        await delivery.read_records(session, api.kit.cipher, Entity.person, [asha])
        assert await session.scalar(count) == 1


async def test_an_account_does_not_see_the_deliveries_of_another(api: Api) -> None:
    await api.kit.load(GOOD)
    body = api.body(await api.one())
    await api.post("/v1/reveal", body)
    # A staff member who is also a member of an account has only the rights of that account.
    who = {"acc": "b", "staff": "support", "mfa": True}
    assert (await api.post("/v1/reveal", body, **who)).json()["charged"] == 1
    other = AccessContext("user-9", "c", Role.member, None, False)
    async with api.kit.database.session(other) as session:
        for table in ("deliveries", "reveals"):
            assert await session.scalar(text(f"SELECT count(*) FROM core.{table}")) == 0  # noqa: S608


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO core.deliveries VALUES ('a', gen_random_uuid(), 'person', '[]', now(), now())",
        "INSERT INTO core.reveals VALUES ('a', 'k', 'u', '', NULL, 0, 0, '[]', now())",
    ],
)
async def test_an_account_cannot_write_its_deliveries(api: Api, statement: str) -> None:
    ctx = AccessContext("user-1", "a", Role.owner, None, False)
    with pytest.raises(DBAPIError, match="row-level security"):
        async with api.kit.database.session(ctx) as session:
            await session.execute(text(statement))


async def test_the_money_moves_without_staff_rights(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    await api.kit.load(GOOD)
    asha = await api.one()
    seen = []
    charge = credits.charge

    async def watched(session: Any, *args: Any) -> int:
        seen.append(await session.scalar(text("SELECT current_setting('app.staff', true)")))
        return await charge(session, *args)

    monkeypatch.setattr(credits, "charge", watched)
    await api.reveal(asha, key="k")
    await api.post("/v1/reveal", api.body(asha), acc="b", staff="finance", mfa=True)
    assert seen == ["", ""]


async def test_a_server_without_keys_reveals_nothing(api: Api) -> None:
    api.app.state.cipher = None
    assert await api.fault(api.body(str(uuid.uuid4()))) == (503, "keys_missing")
