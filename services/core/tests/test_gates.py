"""The market gates in the search, the price, the reveal and the export."""

import json
import uuid
from typing import Any

import pytest
import test_credits
import test_delivery
import test_exports
import test_index
import test_load
import test_search
from conftest import DatabaseUrls, run_as
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_delivery import EMAIL, GOOD, MOBILE, bill
from test_filters import rule
from test_index import RAVI, Index
from test_load import ASHA, Kit
from test_search import URL, Api, load
from test_suppression import STAFF, cities, names, staff, total

from prooflead.control import check, gates
from prooflead.control.gates import UNKNOWN, FieldClass, gate_open, market_of
from prooflead.control.models import Gate, Gates, GatesIn
from prooflead.db import AccessContext, Role
from prooflead.fields.models import Entity
from prooflead.jobs import WORKER

kit = test_load.kit
index = test_index.index
clock = test_credits.clock
api = test_search.api
fresh_snapshots = test_search.fresh_snapshots
paid_api = test_delivery.api

ADMIN = "/v1/admin/gates"
COMPANIES = "/v1/search/company"
REASON = "The lawyer said yes"
INDIA, GERMANY = "+919812345678", "+4915123456789"
KLAUS = ASHA | {
    "full_name": "Klaus Weber",
    "country": "Germany",
    "city": "Berlin",
    EMAIL: "klaus@acme.example",
    "primary_email_status": "valid",
}


def opened(*countries: str, **more: Any) -> Gates:
    return Gates(open=[Gate(country=one) for one in countries], **more)


async def set_gates(kit: Kit, new: Gates) -> None:
    async with kit.database.session(STAFF) as session:
        version = (await gates.active_version(session)).id
        body = GatesIn(gates=new.model_dump(), reason=REASON, version=version)
        await gates.change(session, STAFF, body)


# The rules


def test_the_market_has_all_evidence() -> None:
    company = {"company_country": "India"}
    for person, phones, wanted in (
        ({"country": "India"}, [], "IN"),
        ({"country": "usa"}, ["+14155550123"], "US"),
        # Review Focus 4: all signals stay in the market, so that one closed signal closes it.
        ({"country": "Germany"}, [INDIA], "DE+IN"),
        ({"country": "India"}, [GERMANY], "DE+IN"),
        ({"country": "United States"}, [INDIA], "IN+US"),
        # A country that we cannot read is not the same as no country.
        ({"country": "Ruritania"}, [INDIA], f"IN+{UNKNOWN}"),
        # The company says where the person is only if the person has no country.
        ({"country": None}, [], "IN"),
        ({"country": " "}, [GERMANY], "DE+IN"),
        # A number without a country code says nothing.
        ({"country": "India"}, ["9812345678"], "IN"),
        ({"country": None, "attributes": {"country": "France"}}, [], "FR"),
    ):
        assert market_of(person, company, phones) == wanted, (person, phones)
    assert market_of({"country": "Germany"}, {"company_country": "India"}, []) == "DE"
    assert market_of({}, None, []) == UNKNOWN
    assert market_of({}, None, [INDIA]) == "IN"
    assert market_of({"country": "India"}, None, ["+80012345678"]) == f"IN+{UNKNOWN}"


def test_a_gate_opens_a_country_a_class_and_a_plan() -> None:
    email, phone, everything = FieldClass.email, FieldClass.phone, FieldClass.all
    some = Gates(
        open=[
            Gate(country="IN"),
            Gate(country="FR", field_class=email),
            Gate(country="JP", plans=["growth"]),
        ]
    )
    for plan, country, kind, wanted in (
        ("free", "IN", everything, True),
        ("free", "IN", phone, True),
        ("free", "FR", email, True),
        ("free", "FR", phone, False),
        ("free", "FR", everything, False),
        ("free", "JP", email, False),
        ("growth", "JP", email, True),
        ("free", "DE", email, False),
        ("free", "DE+IN", email, False),
        ("free", "FR+IN", email, True),
        ("free", UNKNOWN, email, False),
        ("free", f"IN+{UNKNOWN}", email, False),
        ("free", "", email, False),
    ):
        assert gate_open(some, plan, country, kind) is wanted, (plan, country, kind)
    assert not gate_open(Gates(open=[]), "growth", "IN", email)


async def test_the_gates_at_the_start(kit: Kit) -> None:
    async with kit.database.session(WORKER) as session:
        first = await gates.active(session)
    assert [(one.country, one.field_class, one.plans) for one in first.open] == [
        ("IN", "all", None),
        ("US", "all", None),
    ]
    assert {"DE", "FR", "GB"} <= set(first.refused_buyers)
    assert not {"IN", "US"} & set(first.refused_buyers)


# The search


async def test_the_search_has_only_open_markets(index: Index, api: Api) -> None:
    """F9-E01, E02 and E07."""
    nowhere = {"country": "", "company_country": ""}
    await load(
        index,
        ASHA,
        KLAUS,
        KLAUS | {"full_name": "Two Signals", EMAIL: "two@acme.example", "mobile_phone": INDIA},
        ASHA | {"full_name": "German Phone", EMAIL: "g@acme.example", "mobile_phone": GERMANY},
        ASHA | {"full_name": "No Country", EMAIL: "n@zeta.example", "company_name": "Zeta",
                "domain": "zeta.example"} | nowhere,
        ASHA | {"full_name": "Sam Hill", EMAIL: "sam@acme.example", "country": "United States"},
    )  # fmt: skip
    assert await names(api) == ["Asha Rao", "Sam Hill"]
    assert (await api.rows({}))["total"] == await total(api) == 2
    assert await cities(api) == {"Pune": 2}
    closed = {"filters": {"all": [rule("country", "is", "Germany")]}}
    assert (await api.rows(closed))["total"] == 0
    assert (await api.call("POST", f"{URL}/total", closed)).json() == {"total": 0}
    # A company without a person stays open in each market.
    assert await names(api, COMPANIES) == ["Acme Pvt Ltd", "Zeta"]
    assert await total(api, COMPANIES) == 2


async def test_a_change_works_at_the_next_request(index: Index, api: Api) -> None:
    """F9-E05. The index does not change."""
    await load(index, ASHA, KLAUS)
    cursor = (await api.rows({}))["cursor"]
    for countries, wanted in (
        (["DE", "IN"], ["Asha Rao", "Klaus Weber"]),
        (["DE"], ["Klaus Weber"]),
        ([], []),
        (["IN"], ["Asha Rao"]),
    ):
        await set_gates(index.kit, opened(*countries))
        assert await names(api) == wanted
        assert await total(api) == len(wanted)
        assert sum((await cities(api)).values()) == len(wanted)
        assert len((await api.rows({"cursor": cursor}))["rows"]) == len(wanted)


async def test_both_markets_must_be_open(index: Index, api: Api) -> None:
    await load(index, KLAUS | {"mobile_phone": INDIA})
    for countries, wanted in ((["DE"], 0), (["IN"], 0), (["DE", "IN"], 1)):
        await set_gates(index.kit, opened(*countries))
        assert (await total(api), len(await names(api))) == (wanted, wanted)


async def test_a_gate_for_one_plan(index: Index, api: Api, database_urls: DatabaseUrls) -> None:
    await run_as(
        database_urls.superuser,
        "INSERT INTO core.account_settings (account_id, plan) VALUES ('rich', 'growth')",
    )
    await load(index, ASHA)
    await set_gates(index.kit, Gates(open=[Gate(country="IN", plans=["growth"])]))
    assert (await total(api), await names(api)) == (0, [])
    assert (await total(api, acc="rich"), await names(api, acc="rich")) == (1, ["Asha Rao"])


async def test_a_new_country_of_the_company_changes_the_market(index: Index, api: Api) -> None:
    alone = ASHA | {"country": ""}
    await load(index, alone, date="2026-01-01")
    assert await total(api) == 1
    company = {key: ASHA[key] for key in ("company_name", "domain")}
    await load(index, company | {"company_country": "Germany"}, date="2026-02-01")
    assert (await total(api), await names(api)) == (0, [])


async def test_an_index_without_markets_shows_no_person(index: Index, api: Api) -> None:
    """An index of an older form, before its rebuild ends."""
    await load(index, ASHA)
    await index.client.request(
        "POST",
        f"/{index.client.prefix}people/_update_by_query?refresh=true",
        {"script": {"source": "ctx._source.remove('market_codes')"}},
    )
    assert await total(api) == 0


# If the gates do not work


async def test_no_record_goes_out_without_the_gates(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    await bill(index.kit)
    await load(index, ASHA | {"primary_email_status": "valid"})
    asha = str((await index.kit.people())[0]["id"])
    body = {"entity": "person", "ids": [asha], "fields": [EMAIL], "key": "k1"}
    requests: list[tuple[str, dict[str, Any]]] = [
        (URL, {}), (f"{URL}/total", {}), (f"{URL}/counts", {"fields": [{"field": "city"}]}),
        ("/v1/price", body), ("/v1/reveal", body),
    ]  # fmt: skip

    async def refused() -> None:
        for path, one in requests:
            answer = await api.call("POST", path, one)
            assert answer.status_code == 500, path
            assert "rows" not in answer.text

    async with index.kit.database.session(WORKER) as session:
        first = json.dumps((await gates.active_version(session)).gates)
    superuser = index.kit.urls.superuser
    off = "SET session_replication_role = replica"
    row = "INSERT INTO core.gate_versions (gates, created_by, reason) VALUES"
    await run_as(superuser, off, f"{row} ('{{\"open\": 1}}', 'staff-1', 'Not a correct form')")
    await refused()
    await run_as(superuser, off, "DELETE FROM core.gate_versions")
    await refused()
    await run_as(superuser, f"{row} ('{first}', 'system', 'Start values')")
    assert await total(api) == 1

    async def broken(*args: Any) -> Any:
        raise ConnectionError

    monkeypatch.setattr(gates, "active", broken)
    await refused()
    assert await index.kit.all("SELECT * FROM core.deliveries") == []


async def test_the_check_needs_staff_rights(kit: Kit) -> None:
    member = AccessContext("user-1", "a", Role.member, None, False)
    async with kit.database.session(member) as session:
        with pytest.raises(LookupError):
            await check.allowed(session, kit.cipher, "a", Entity.person, [uuid.uuid4()])


# The price, the reveal and the export


async def test_a_reveal_of_a_closed_market(paid_api: test_delivery.Api) -> None:
    kit = paid_api.kit
    await kit.load(GOOD, KLAUS)
    klaus, asha = await paid_api.one("Klaus Weber"), await paid_api.one()
    assert [row["id"] for row in (await paid_api.price([klaus, asha]))["rows"]] == [asha]
    found = await paid_api.reveal(klaus)
    assert (found["rows"], found["charged"]) == ([], 0)
    body = paid_api.body(asha)
    assert (await paid_api.post("/v1/reveal", body)).json()["charged"] == 1
    await set_gates(kit, opened("DE"))
    # The answer of an earlier request also has no value now.
    assert (await paid_api.post("/v1/reveal", body)).json()["rows"] == []
    assert (await paid_api.reveal(klaus))["charged"] == 1


async def test_the_company_of_a_closed_person_is_for_sale(paid_api: test_delivery.Api) -> None:
    """F9-E02."""
    await paid_api.kit.load(KLAUS | {"company_country": "Germany"})
    [company] = await paid_api.kit.companies()
    more = {"entity": "company", "purpose": "export"}
    assert (await paid_api.price(str(company["id"]), ["company_name"], **more))["credits"] == 1
    klaus = await paid_api.one("Klaus Weber")
    assert (await paid_api.price(klaus, ["company_name"], purpose="export"))["rows"] == []


async def test_a_change_during_an_open_export(paid_api: test_delivery.Api) -> None:
    """F9-E05: the check runs again at the delivery."""
    await test_delivery.set_plan(paid_api.kit)
    shop = test_exports.Shop(paid_api)
    first, second = test_exports.people(2)
    await shop.kit.load(first | {"country": "India"}, second | {"country": "United States"})

    async def close_india() -> None:
        await set_gates(shop.kit, opened("US"))

    shop.checks.during = close_india
    done = await shop.run()
    assert (done["delivered"], done["charged"], done["left_out"]) == (1, 1, {"removed": 1})
    [row] = await shop.table(done["id"])
    assert "p001@acme.example" in row.values()


async def test_a_gate_for_emails_only(index: Index, api: Api) -> None:
    await run_as(
        index.kit.urls.superuser,
        "INSERT INTO core.account_settings (account_id, plan) VALUES ('a', 'starter')",
    )
    await bill(index.kit)
    await load(index, RAVI | {"primary_email_status": "valid"})
    await set_gates(index.kit, Gates(open=[Gate(country="IN", field_class=FieldClass.email)]))
    [row] = (await api.rows({"columns": ["full_name", EMAIL, MOBILE]}))["rows"]
    assert row["values"] == {"full_name": "Ravi Nair", EMAIL: "r•••@beta.example"}
    body = {"entity": "person", "ids": [row["id"]], "fields": [EMAIL, MOBILE], "key": "k1"}
    answer = await api.call("POST", "/v1/reveal", body)
    [found] = answer.json()["rows"]
    assert (set(found["contacts"]), found["reasons"][MOBILE]) == ({EMAIL}, "empty")
    assert "9812345678" not in answer.text


# The buyer


async def test_a_buyer_in_a_refused_country(index: Index, api: Api) -> None:
    """F9-E03. The IP address of the buyer has no effect (F9-E06)."""
    await load(index, ASHA)
    await bill(index.kit, "US")
    assert await total(api) == 1
    await set_gates(index.kit, opened("IN", "US", refused_buyers=["US"]))
    asha = str((await index.kit.people())[0]["id"])
    body = {"entity": "person", "ids": [asha], "fields": [EMAIL], "key": "k1"}
    for path, one in (
        (URL, {}), (COMPANIES, {}), (f"{URL}/total", {}),
        (f"{URL}/counts", {"fields": [{"field": "city"}]}),
        ("/v1/price", body), ("/v1/reveal", body),
    ):  # fmt: skip
        answer = await api.call("POST", path, one)
        assert answer.status_code == 403, path
        assert answer.json()["error"]["code"] == "country_refused"
    # A different account, without a billing country.
    assert await total(api, acc="b") == 1


async def test_a_refused_buyer_during_an_open_export(paid_api: test_delivery.Api) -> None:
    await test_delivery.set_plan(paid_api.kit)
    shop = test_exports.Shop(paid_api)
    await shop.kit.load(*test_exports.people(2))
    await bill(shop.kit, "US")
    before = await shop.money()

    async def refuse() -> None:
        await set_gates(shop.kit, opened("IN", "US", refused_buyers=["US"]))

    shop.checks.during = refuse
    one = (await shop.order())["id"]
    await shop.work().run(uuid.UUID(one))
    done = await shop.read(one)
    assert (done["delivered"], done["fault"]) == (0, "country_refused")
    assert await shop.money() == before


async def test_the_start_values_refuse_a_buyer(paid_api: test_delivery.Api) -> None:
    """A customer of a refused country gets nothing, also without a payment."""
    await test_delivery.set_plan(paid_api.kit)
    await paid_api.kit.load(GOOD)
    body = {"entity": "person", "ids": await paid_api.ids(), "fields": [EMAIL], "key": "k1"}
    await bill(paid_api.kit, "DE")
    answer = await paid_api.post("/v1/reveal", body)
    assert (answer.status_code, answer.json()["error"]["code"]) == (403, "country_refused")


async def test_a_buyer_without_a_country_gets_no_contact(paid_api: test_delivery.Api) -> None:
    await test_delivery.set_plan(paid_api.kit)
    await run_as(paid_api.kit.urls.superuser, "TRUNCATE core.billing_accounts CASCADE")
    await paid_api.kit.load(GOOD)
    shop = test_exports.Shop(paid_api)
    ids = await paid_api.ids()
    body = {"entity": "person", "ids": ids, "fields": [EMAIL], "key": "k1"}
    # The price needs no country, so that the customer can look first.
    assert (await paid_api.post("/v1/price", body)).status_code == 200
    for path, one in (("/v1/reveal", body), (test_exports.URL, shop.body(ids))):
        answer = await paid_api.post(path, one)
        assert (answer.status_code, answer.json()["error"]["code"]) == (409, "country_missing")
    assert await paid_api.charges() == []


# The routes


def form(new: Gates, version: int, reason: str = REASON) -> dict[str, Any]:
    return {"gates": new.model_dump(mode="json"), "version": version, "reason": reason}


async def test_staff_change_the_gates(index: Index, api: Api) -> None:
    [first] = (await api.call("GET", ADMIN, **staff())).json()["rows"]
    assert first["created_by"] == "system"
    answer = await api.call("POST", ADMIN, form(opened("IN"), first["id"]), **staff("compliance"))
    assert answer.status_code == 201, answer.text
    new = answer.json()
    assert (new["gates"]["open"], new["reason"], new["created_by"]) == (
        [{"country": "IN", "field_class": "all", "plans": None}], REASON, "staff-1",
    )  # fmt: skip
    page = (await api.call("GET", f"{ADMIN}?limit=1", **staff("support"))).json()
    assert (page["rows"], page["next_before"]) == ([new], new["id"])
    older = await api.call("GET", f"{ADMIN}?before={new['id']}", **staff())
    assert older.json() == {"rows": [first], "next_before": None}
    [row] = await index.kit.all("SELECT * FROM core.audit_log")
    assert (row["action"], row["target"], row["reason"], row["actor_id"]) == (
        "gates.change", f"gate_version:{new['id']}", REASON, "staff-1",
    )  # fmt: skip
    assert (row["before"], row["after"]) == (first["gates"], new["gates"])

    # Somebody changed the gates after this person read them.
    late = await api.call("POST", ADMIN, form(opened("US"), first["id"]), **staff())
    assert (late.status_code, late.json()["error"]["code"]) == (409, "gates_changed")
    assert len(await index.kit.all("SELECT * FROM core.gate_versions")) == 2
    assert len(await index.kit.all("SELECT * FROM core.audit_log")) == 1


async def test_a_change_without_an_audit_row_does_not_happen(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*args: Any) -> Any:
        raise ConnectionError

    [first] = (await api.call("GET", ADMIN, **staff())).json()["rows"]
    monkeypatch.setattr(gates, "record", broken)
    answer = await api.call("POST", ADMIN, form(opened(), first["id"]), **staff())
    assert answer.status_code == 500
    assert len(await index.kit.all("SELECT * FROM core.gate_versions")) == 1


async def test_who_can_change_the_gates(api: Api) -> None:
    [first] = (await api.call("GET", ADMIN, **staff())).json()["rows"]
    body = form(opened("DE"), first["id"])
    for role in ("support", "operations", "finance"):
        assert (await api.call("POST", ADMIN, body, **staff(role))).status_code == 403
    for role in ("operations", "finance"):
        assert (await api.call("GET", ADMIN, **staff(role))).status_code == 403
    for who in ({"role": "owner"}, staff(mfa=False)):
        assert (await api.call("GET", ADMIN, **who)).status_code == 403
        assert (await api.call("POST", ADMIN, body, **who)).status_code == 403


async def test_an_incorrect_change(api: Api) -> None:
    [first] = (await api.call("GET", ADMIN, **staff())).json()["rows"]
    good = form(opened("IN"), first["id"])
    india = {"country": "IN", "field_class": "all", "plans": None}
    for change in (
        {"reason": ""},
        {"reason": "ask asha@acme.example"},
        {"gates": {"open": [india | {"country": UNKNOWN}], "refused_buyers": []}},
        {"gates": {"open": [india | {"country": "XX"}], "refused_buyers": []}},
        {"gates": {"open": [india, india], "refused_buyers": []}},
        {"gates": {"open": [india | {"plans": []}], "refused_buyers": []}},
        {"gates": {"open": [india | {"plans": ["nope"]}], "refused_buyers": []}},
        {"gates": {"open": [india], "refused_buyers": ["XX"]}},
        # All values are necessary, so that a change cannot empty the list by accident.
        {"gates": {"open": [india]}},
    ):
        answer = await api.call("POST", ADMIN, good | change, **staff())
        assert answer.status_code == 422, change


async def test_staff_see_the_signals_of_a_person(index: Index, api: Api) -> None:
    """F9-E01: the signals are visible to staff, without the phone number."""
    await load(index, KLAUS | {"mobile_phone": INDIA})
    [person] = await index.kit.people()
    answer = await api.call("GET", f"{ADMIN}/people/{person['id']}", **staff("support"))
    assert answer.json() == {
        "market": "DE+IN",
        "country": "DE",
        "company_country": "IN",
        "phone_countries": ["IN"],
        "open_plans": [],
    }
    await set_gates(index.kit, opened("DE", "IN"))
    answer = await api.call("GET", f"{ADMIN}/people/{person['id']}", **staff())
    assert "free" in answer.json()["open_plans"]
    missing = await api.call("GET", f"{ADMIN}/people/{uuid.uuid4()}", **staff())
    assert missing.status_code == 404
    assert (await api.call("GET", f"{ADMIN}/people/{person['id']}")).status_code == 403


# The table


async def test_the_versions_do_not_change(kit: Kit) -> None:
    member = AccessContext("user-1", "a", Role.owner, None, False)
    add = text(
        "INSERT INTO core.gate_versions (gates, created_by, reason) VALUES ('{}', 'x', 'A reason')"
    )
    async with kit.database.session(member) as session:
        assert (await session.execute(text("SELECT * FROM core.gate_versions"))).all() == []
    with pytest.raises(DBAPIError, match="row-level security"):
        async with kit.database.session(member) as session:
            await session.execute(add)
    for statement in ("UPDATE core.gate_versions SET reason = 'Other'",
                      "DELETE FROM core.gate_versions"):  # fmt: skip
        with pytest.raises(DBAPIError, match="permission denied"):
            async with kit.database.session(STAFF) as session:
                await session.execute(text(statement))
        with pytest.raises(DBAPIError, match="append-only"):
            await run_as(kit.urls.superuser, statement)
    with pytest.raises(DBAPIError, match="check constraint"):
        async with kit.database.session(STAFF) as session:
            await session.execute(
                text("INSERT INTO core.gate_versions (gates, created_by, reason)"
                     " VALUES ('{}', 'staff-1', '    ')")
            )  # fmt: skip


def test_a_closed_class_takes_its_facts_with_it(kit: Kit) -> None:
    """The line type of a phone tells that there is a phone."""
    sealed = kit.cipher.seal(json.dumps({MOBILE: INDIA, EMAIL: "asha@acme.example"}))
    person = {
        "contacts": sealed,
        "primary_email_status": "Deliverable",
        "city": "Pune",
        "attributes": {"mobile_phone_line_type": "mobile", "mobile_phone_shared": False, "x": 1},
    }
    left = gates.without_closed(kit.cipher, person, {FieldClass.email})
    assert left["attributes"] == {"x": 1}
    assert (left["primary_email_status"], left["city"]) == ("Deliverable", "Pune")
    left = gates.without_closed(kit.cipher, person, {FieldClass.phone})
    assert left["primary_email_status"] is None
    assert left["attributes"] == person["attributes"]


async def test_the_country_of_an_older_source_also_counts(kit: Kit) -> None:
    await kit.load(ASHA | {"country": "Germany"})
    second = await kit.load(ASHA)
    [person] = await kit.all("SELECT * FROM core.people")
    assert market_of(person, None, []) == "DE+IN"
    await kit.undo(second)
    [person] = await kit.all("SELECT * FROM core.people")
    assert market_of(person, None, []) == "DE"
