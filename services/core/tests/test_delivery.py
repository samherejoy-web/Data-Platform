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
from prooflead.control import check
from prooflead.credits import service as credits
from prooflead.db import AccessContext, Role
from prooflead.delivery import service as delivery
from prooflead.errors import ApiError
from prooflead.fields.models import Entity
from prooflead.jobs import WORKER
from prooflead.logging import configure_logging
from prooflead.rates.models import DEFAULT_CARD, RateCard
from prooflead.rates.service import active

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
    await bill(kit)
    await bill(kit, account="b")
    yield found
    await found.http.aclose()
    await app.state.database.dispose()


async def bill(kit: Kit, country: str = "US", account: str = "a") -> None:
    """The billing country. Without it, an account gets no contact values."""
    await run_as(
        kit.urls.superuser,
        "INSERT INTO core.billing_accounts (account_id, country)"  # noqa: S608
        f" VALUES ('{account}', '{country}')"
        " ON CONFLICT (account_id) DO UPDATE SET country = excluded.country",
    )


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
    assert (part["covers"], part["worth"]) == (part["delivered"], 1)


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


async def items(api: Api) -> list[Any]:
    return [item for row in await api.kit.all("SELECT paid FROM core.deliveries ORDER BY first_at")
            for item in row["paid"]]  # fmt: skip


async def test_a_covered_address_is_not_a_delivered_address(api: Api, clock: Clock) -> None:
    await api.kit.load(GOOD | {SECOND: "asha@home.example"})
    asha = await api.one()

    def digest(value: str) -> str:
        return api.kit.cipher.digest("email", value).hex()

    first, second = digest(GOOD[EMAIL]), digest("asha@home.example")
    # The second address is Unknown, so the account does not get it.
    await api.reveal(asha, [EMAIL, SECOND])
    [bought] = await items(api)
    assert (sorted(bought["covers"]), bought["delivered"]) == (sorted([first, second]), [first])
    clock.move(days=20)
    await api.reveal(asha, [EMAIL, SECOND], allow_unknown=True)
    await api.reveal(asha, [EMAIL, SECOND], allow_unknown=True)
    [_, later] = await items(api)
    assert (later["covers"], later["delivered"], later["fields"]) == ([], [second], [SECOND])
    assert (later["credits"], later["worth"], later["charge"]) == (0, 1, bought["charge"])
    assert later["at"] == clock.now.isoformat()
    # The later delivery does not extend the free time.
    clock.move(days=346)
    assert (await api.reveal(asha))["charged"] == 1


async def test_a_mobile_in_a_different_field_has_the_mobile_price(paid: Api) -> None:
    await paid.kit.load(RAVI | {WORK: RAVI[MOBILE], MOBILE: ""})
    assert (await paid.reveal(await paid.one("Ravi Nair"), [WORK]))["charged"] == 5


async def test_the_highest_price_of_a_number_applies(paid: Api) -> None:
    await paid.kit.load(RAVI)
    ravi = await paid.one("Ravi Nair")
    # This field has no line type, and the user does not select the mobile field.
    await change(paid.kit, ravi, home_phone=RAVI[MOBILE])
    assert (await paid.reveal(ravi, ["home_phone"]))["charged"] == 5
    assert (await paid.reveal(ravi, [MOBILE]))["charged"] == 0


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


async def test_two_company_requests_round_up_separately(paid: Api) -> None:
    firms = [str(one) for one in await firms_of(paid, 2)]
    options = {"entity": "company", "fields": ["company_phone"]}
    for number, firm in enumerate(firms):
        await change(paid.kit, firm, "companies", company_phone=f"+91222654321{number}")
        assert (await paid.reveal(firm, **options))["charged"] == 1


# Rights and limits


async def test_the_details_of_a_contact_need_their_own_field(paid: Api) -> None:
    await paid.kit.load(RAVI | {"mobile_phone_do_not_call": "yes"})
    ravi = await paid.one("Ravi Nair")
    await change(paid.kit, ravi, mobile_phone_extension="77", primary_email_catch_all=False)
    body = paid.body(ravi, [EMAIL, MOBILE])
    before = (await paid.post("/v1/reveal", body)).json()["rows"][0]["contacts"]
    assert (before[MOBILE]["extension"], before[EMAIL]["catch_all"]) == ("77", False)
    await run_as(
        paid.kit.urls.superuser,
        "UPDATE core.field_defs SET min_plan = 'growth' WHERE key IN"
        " ('mobile_phone_extension', 'mobile_phone_line_type', 'primary_email_status',"
        " 'primary_email_catch_all', 'mobile_phone_do_not_call')",
    )
    after = (await paid.post("/v1/reveal", body)).json()["rows"][0]["contacts"]
    assert (after[MOBILE]["extension"], after[MOBILE]["line_type"]) == (None, None)
    assert (after[EMAIL]["status"], after[EMAIL]["catch_all"]) == (None, None)
    # This flag protects a person, so it always comes with the number.
    assert after[MOBILE]["do_not_call"] is True


async def test_an_old_key_follows_the_present_rights(paid: Api) -> None:
    await paid.kit.load(RAVI)
    body = paid.body(await paid.one("Ravi Nair"), [EMAIL, MOBILE])
    first = (await paid.post("/v1/reveal", body)).json()
    assert len(first["rows"][0]["contacts"]) == 2
    await set_plan(paid.kit, "free")
    again = (await paid.post("/v1/reveal", body)).json()
    assert (again["charged"], list(again["rows"][0]["contacts"])) == (6, [EMAIL])
    await run_as(
        paid.kit.urls.superuser,
        "UPDATE core.field_defs SET visible = false WHERE key = 'primary_email'",
    )
    assert (await paid.post("/v1/reveal", body)).json()["rows"][0]["contacts"] == {}


async def test_a_price_and_a_reveal_have_the_same_rules(paid: Api) -> None:
    firms = [str(one) for one in await firms_of(paid, 1)]
    ids = await paid.ids()
    for entity, one, field in (("company", firms, "company_name"), ("person", ids, "title")):
        body = paid.body(one, [field], entity=entity)
        for path in ("/v1/price", "/v1/reveal"):
            assert await paid.fault(body, path) == (422, "invalid_request")
        found = await paid.price(one, [field], entity=entity, purpose="export")
        assert found["credits"] == 1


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
        raise ConnectionError(f"{GOOD[EMAIL]} +919812345678 9812345678")

    with monkeypatch.context() as patch:
        patch.setattr(delivery, "save_deliveries", broken)
        answer = await api.post("/v1/reveal", api.body(asha))
    assert answer.status_code == 500
    assert await api.charges() == []
    await api.reveal(asha)
    output = capsys.readouterr().out
    assert '"reveal"' in output
    assert "9812345678" not in output + answer.text
    assert "asha.rao" not in output + answer.text


async def test_the_log_records_have_no_contact_value(
    paid: Api, caplog: pytest.LogCaptureFixture
) -> None:
    """The formatter removes emails, so this test reads the records before the formatter."""
    await paid.kit.load(RAVI)
    with caplog.at_level("DEBUG", "prooflead"):
        await paid.reveal(await paid.one("Ravi Nair"), [EMAIL, MOBILE, WORK])
    everything = str([vars(record) for record in caplog.records])
    assert "prooflead.delivery" in everything
    for value in ("9812345678", "2226543210", "ravi@"):
        assert value not in everything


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

    monkeypatch.setattr(check, "allowed", nothing)
    # Also in the answer of an earlier request.
    assert (await api.post("/v1/reveal", body)).json()["rows"] == []
    assert (await api.reveal(asha))["rows"] == []


async def test_a_merged_record_gives_the_record_that_stays(api: Api) -> None:
    # Without a country, the market gates refuse the second record.
    linked = {"full_name": "Asha Rao", "person_linkedin_url": f"{test_load.PROFILE}asha-rao",
              "country": "India"}  # fmt: skip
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
    found = await paid.price(ids, fields, purpose="export")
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
    assert (await paid.price(ids, fields, purpose="export"))["credits"] == 0


async def export(
    api: Api, group: list[uuid.UUID], keys: list[str], request: str | None = "export:1",
    entity: Entity = Entity.person, checks: Any = None, card: Any = DEFAULT_CARD,
) -> list[Any]:  # fmt: skip
    """The steps of one group of an export, in their order."""
    ctx = AccessContext("user-1", "a", Role.member, None, False)
    async with api.kit.database.session(ctx) as session:
        now = await credits.lock_account(session, "a")
        fields = await delivery.chosen_fields(session, "a", entity, keys)
        records = await delivery.read_records(session, api.kit.cipher, "a", entity, group)
        if checks is not None:
            delivery.use_checks(records, checks)
        priced = await delivery.price_records(
            session, "a", records, fields, card, now=now, request=request, whole_records=True
        )
        await delivery.check_limits(session, "a", priced, card, now)
        total = sum(item.credits for item in priced)
        charge = None
        if total:
            key = f"{request}:{uuid.uuid4().hex}"
            charge = await credits.charge(session, "a", total, key, "user-1")
        await delivery.save_deliveries(session, "a", priced, charge, "user-1", now, request=request)
        return priced


async def firms_of(api: Api, count: int) -> list[uuid.UUID]:
    await api.kit.load(
        *(RAVI | {"company_name": f"Firm {n}", "domain": f"firm{n}.example"} for n in range(count))
    )
    return [row["id"] for row in await api.kit.companies()]


async def test_groups_of_companies_have_one_price(paid: Api) -> None:
    """The count of the companies is in the database, so a new worker can continue."""
    firms = await firms_of(paid, 7)
    prices = []
    for group in (firms[:3], firms[3:]):
        priced = await export(paid, group, ["company_name"], entity=Entity.company)
        prices.append(sum(item.credits for item in priced))
    assert prices == [1, 1]
    # Two requests round up separately.
    await set_card(paid.kit, repeat_free_months=0)
    rows = {"entity": "company", "purpose": "export"}
    assert (await paid.price([str(one) for one in firms[:3]], ["domain"], **rows))["credits"] == 1
    assert (await paid.price([str(one) for one in firms[3:]], ["domain"], **rows))["credits"] == 1


async def test_two_groups_pay_for_one_company_one_time(paid: Api) -> None:
    await paid.kit.load(RAVI, RAVI | {"full_name": "Meera Das", EMAIL: "meera@beta.example",
                                      MOBILE: "", WORK: ""})  # fmt: skip
    [firm] = await paid.kit.companies()
    await change(paid.kit, str(firm["id"]), "companies", company_phone="+912226543211")
    card = DEFAULT_CARD.model_copy(update={"repeat_free_months": 0})
    prices = []
    for one in await paid.ids():
        priced = await export(paid, [uuid.UUID(one)], [EMAIL, "company_phone"], card=card)
        prices.append(sum(item.credits for item in priced))
    assert prices == [2, 1]


async def test_a_person_without_contact_fields_costs_an_email_record(paid: Api) -> None:
    await paid.kit.load(GOOD, RAVI)
    [asha, ravi] = [uuid.UUID(one) for one in await paid.ids()]
    [first] = await export(paid, [asha], ["full_name", "title", "skills"])
    assert first.credits == 1
    assert first.reasons == {"full_name": "charged", "title": "charged", "skills": "empty"}
    [again] = await export(paid, [asha], ["full_name"])
    assert (again.credits, again.reasons) == (0, {"full_name": "paid_before"})
    # The email is a new part of this record.
    [email] = await export(paid, [asha], ["full_name", EMAIL])
    assert (email.credits, email.reasons) == (1, {EMAIL: "charged"})
    # A record with a paid email is the same record again.
    await paid.reveal(str(ravi))
    [names] = await export(paid, [ravi], ["full_name"])
    assert names.credits == 0
    # The phone of the company does not make the person free.
    await change(paid.kit, str(asha), city="Pune")
    found = await paid.price(str(asha), ["title", EMAIL], purpose="export")
    assert found["credits"] == 0


async def test_an_export_uses_a_check_only_for_the_same_address(paid: Api) -> None:
    await paid.kit.load(ASHA, GOOD | {"full_name": "Meera Das", EMAIL: "meera@acme.example"})
    ids = [uuid.UUID(one) for one in await paid.ids()]
    ctx = AccessContext("user-1", "a", Role.member, None, False)
    async with paid.kit.database.session(ctx) as session:
        fields = await delivery.chosen_fields(session, "a", Entity.person, [EMAIL])
        records = await delivery.read_records(session, paid.kit.cipher, "a", Entity.person, ids)
    wanted = delivery.addresses(records, fields)
    assert sorted(wanted.values()) == ["asha.rao@acme.example", "meera@acme.example"]
    good = delivery.EmailState("deliverable", False, "2026-12-26")
    checks = dict.fromkeys(wanted, good)
    # The address changes between the check and the lock.
    await change(paid.kit, str(ids[1]), primary_email="new@acme.example")
    asha, meera = await export(paid, ids, [EMAIL], checks=checks)
    assert (asha.credits, asha.reasons) == (1, {EMAIL: "charged"})
    assert (meera.credits, meera.reasons) == (0, {EMAIL: "unknown"})


# The limits of records


async def set_limits(kit: Kit, status: str, limit: int | None, plan: str = "starter") -> None:
    await set_plan(kit, plan, status)
    value = "NULL" if limit is None else limit
    await run_as(
        kit.urls.superuser,
        f"UPDATE core.account_settings SET daily_export_limit = {value}",  # noqa: S608
    )


async def people(api: Api, count: int) -> list[str]:
    await api.kit.load(
        *(GOOD | {"full_name": f"P {n:02}", EMAIL: f"p{n}@acme.example"} for n in range(count))
    )
    return await api.ids()


async def test_an_account_without_approval_has_a_total_limit(api: Api, clock: Clock) -> None:
    await set_card(api.kit, approval_over_records=3)
    ids = await people(api, 5)
    await api.reveal(ids[:2])
    # An export and a reveal have one limit.
    await export(api, [uuid.UUID(ids[2])], [EMAIL], card=await card_of(api))
    assert await api.fault(api.body(ids[3])) == (403, "approval_needed")
    clock.move(days=40)
    assert await api.fault(api.body(ids[3])) == (403, "approval_needed")
    with pytest.raises(ApiError) as error:
        await export(api, [uuid.UUID(ids[4])], [EMAIL], card=await card_of(api))
    assert error.value.code == "approval_needed"
    # These records are free, so they do not count.
    assert (await api.reveal(ids[:3]))["charged"] == 0
    await set_plan(api.kit, "free")
    assert (await api.reveal(ids[3:]))["charged"] == 2


async def card_of(api: Api) -> Any:
    async with api.kit.database.session(WORKER) as session:
        return RateCard.model_validate((await active(session)).card)


async def test_the_daily_limit_comes_from_the_nearest_setting(paid: Api, clock: Clock) -> None:
    ids = await people(paid, 9)
    await set_card(paid.kit, daily_export_limit=1, plans={"starter": {"daily_export_limit": 2}})
    await paid.reveal(ids[0])
    await paid.reveal(ids[1])
    assert await paid.fault(paid.body(ids[2])) == (403, "daily_limit")
    # The same records again do not count.
    assert (await paid.reveal(ids[:2]))["charged"] == 0
    await set_limits(paid.kit, "approved", 3)
    await paid.reveal(ids[2])
    assert await paid.fault(paid.body(ids[3])) == (403, "daily_limit")
    clock.move(days=1)
    assert await paid.fault(paid.body(ids[3:7])) == (403, "daily_limit")
    await paid.reveal(ids[3:6])
    # The card of the plan is not above this one.
    await set_limits(paid.kit, "approved", None, "growth")
    clock.move(days=1)
    await paid.reveal(ids[6])
    assert await paid.fault(paid.body(ids[7])) == (403, "daily_limit")
    assert len(await paid.charges()) == 5


async def test_a_new_part_of_a_record_of_today_counts_one_time(paid: Api) -> None:
    await paid.kit.load(GOOD, RAVI)
    await set_limits(paid.kit, "approved", 1)
    ravi = await paid.one("Ravi Nair")
    await paid.reveal(ravi)
    assert (await paid.reveal(ravi, [MOBILE]))["charged"] == 5
    assert await paid.fault(paid.body(await paid.one())) == (403, "daily_limit")


async def test_parallel_reveals_do_not_go_above_the_limit(paid: Api) -> None:
    ids = await people(paid, 6)
    await set_limits(paid.kit, "approved", 2)
    found = await asyncio.gather(*(paid.post("/v1/reveal", paid.body(one)) for one in ids))
    assert sorted(one.status_code for one in found) == [200] * 2 + [403] * 4


# The maximum price


async def test_a_reveal_above_the_maximum_price_is_refused(paid: Api) -> None:
    await paid.kit.load(RAVI)
    ravi = await paid.one("Ravi Nair")
    fields = [EMAIL, MOBILE]
    body = paid.body(ravi, fields, max_credits=5)
    assert await paid.fault(body) == (409, "price_changed")
    assert await paid.kit.all("SELECT * FROM core.deliveries") == []
    assert await paid.charges() == []
    assert (await paid.reveal(ravi, fields, max_credits=6, key=body["key"]))["charged"] == 6
    assert (await paid.reveal(ravi, fields, max_credits=0))["charged"] == 0
    assert await paid.fault(paid.body(ravi, max_credits=-1)) == (422, "invalid_request")


async def test_a_new_card_during_the_wait_applies(paid: Api) -> None:
    """The transaction starts before the new card, and it gets the lock after it."""
    await paid.kit.load(GOOD)
    asha = await paid.one()
    lock = text("SELECT pg_advisory_xact_lock(hashtext('credits'), hashtext('a'))")
    # Other test databases on this server also have locks.
    waits = text(
        "SELECT count(*) FROM pg_locks l JOIN pg_database d ON d.oid = l.database"
        " WHERE d.datname = current_database() AND l.locktype = 'advisory' AND NOT l.granted"
    )
    async with paid.kit.database.session(WORKER) as session:
        await session.execute(lock)
        task = asyncio.create_task(paid.reveal(asha))
        while not await session.scalar(waits):  # noqa: ASYNC110 - no event exists
            await asyncio.sleep(0.02)
        await set_card(paid.kit, email_record=3)
    assert (await task)["charged"] == 3


# Row security


async def test_the_rights_for_records_end_after_the_read(api: Api) -> None:
    await api.kit.load(GOOD)
    asha = uuid.UUID(await api.one())
    ctx = AccessContext("user-1", "a", Role.member, None, False)
    count = text("SELECT count(*) FROM core.people")
    async with api.kit.database.session(ctx) as session:
        [record] = await delivery.read_records(session, api.kit.cipher, "a", Entity.person, [asha])
        assert await session.scalar(count) == 0
        assert "asha.rao" not in repr(record)
    async with api.kit.database.session(WORKER) as session:
        await delivery.read_records(session, api.kit.cipher, "a", Entity.person, [asha])
        assert await session.scalar(count) == 1


@pytest.mark.parametrize("fault", ["database", "python"])
async def test_the_rights_end_after_an_error(api: Api, fault: str) -> None:
    await api.kit.load(GOOD)
    ctx = AccessContext("user-1", "a", Role.member, None, False)
    count = text("SELECT count(*) FROM core.people")
    async with api.kit.database.session(ctx) as session:
        with pytest.raises((DBAPIError, ValueError)):
            async with delivery.staff_rights(session):
                assert await session.scalar(count) == 1
                if fault == "python":
                    raise ValueError
                await session.execute(text("SELECT 1 / 0"))
        # Also in the same transaction, if a caller catches the error.
        assert await session.scalar(count) == 0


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
    seen: dict[str, set[str]] = {}

    def watch(name: str) -> None:
        real = getattr(credits, name)

        async def watched(session: Any, *args: Any) -> Any:
            staff = await session.scalar(text("SELECT current_setting('app.staff', true)"))
            seen.setdefault(name, set()).add(staff)
            return await real(session, *args)

        monkeypatch.setattr(credits, name, watched)

    for name in ("lock_account", "charge", "balance"):
        watch(name)
    await api.reveal(asha)
    await api.post("/v1/reveal", api.body(asha), acc="b", staff="finance", mfa=True)
    assert seen == {"lock_account": {""}, "charge": {""}, "balance": {""}}


async def test_a_server_without_keys_reveals_nothing(api: Api) -> None:
    api.app.state.cipher = None
    assert await api.fault(api.body(str(uuid.uuid4()))) == (503, "keys_missing")
