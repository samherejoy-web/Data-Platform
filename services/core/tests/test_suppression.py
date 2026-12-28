"""The suppression lists in the search, the price, the reveal, the export and the import."""

import asyncio
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import test_credits
import test_delivery
import test_exports
import test_index
import test_load
import test_search
from conftest import DatabaseUrls, claims, run_as, sign
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_credits import FREE
from test_delivery import EMAIL, GOOD, SECOND, export
from test_index import RAVI, Index
from test_load import ASHA, PROFILE, Kit
from test_search import URL, Api, load

from prooflead.companies.tree import LOCK
from prooflead.control import check, entries, suppression
from prooflead.control.keys import ACCOUNT_KINDS, GLOBAL_KINDS, Key, Kind, hash_keys
from prooflead.control.models import Source
from prooflead.db import AccessContext, StaffRole
from prooflead.fields.models import Entity
from prooflead.imports.load import fill_hashes
from prooflead.jobs import WORKER
from prooflead.worker import keep_suppression

kit = test_load.kit
index = test_index.index
clock = test_credits.clock
api = test_search.api
fresh_snapshots = test_search.fresh_snapshots
paid_api = test_delivery.api

ADMIN = "/v1/admin/suppression"
OWN = "/v1/suppression"
REASON = "The person asked for it"
STAFF = AccessContext("staff-1", None, None, StaffRole.compliance, True)
ASHA_EMAIL = "asha.rao@acme.example"
HOME = "asha@home.example"


def staff(role: str = "superadmin", sub: str = "staff-1", **more: Any) -> dict[str, Any]:
    return {"sub": sub, "acc": None, "role": None, "staff": role, "mfa": True} | more


async def suppress(kit: Kit, *values: str, kind: str = "email", source: str = "opt_out") -> int:
    keys = hash_keys(
        kit.cipher, [Key(kind=Kind(kind), value=value) for value in values], GLOBAL_KINDS
    )
    assert not keys.refused
    async with kit.database.session(STAFF) as session:
        return await suppression.suppress(session, STAFF, keys.good, Source(source), REASON)


async def settle(index: Index) -> None:
    """The work of the worker after a change."""
    while await suppression.match_new(index.database):
        pass
    await index.copy()
    await index.client.request("POST", f"/{index.client.prefix}*/_refresh")


async def names(api: Api, path: str = URL, **who: Any) -> list[str]:
    key = "company_name" if path.endswith("company") else "full_name"
    found = await api.rows({"columns": [key]}, path, **who)
    return sorted(row["values"][key] for row in found["rows"])


async def total(api: Api, path: str = URL, **who: Any) -> int:
    answer = await api.call("POST", f"{path}/total", {}, **who)
    assert answer.status_code == 200, answer.text
    return int(answer.json()["total"])


async def cities(api: Api, **who: Any) -> dict[str, int]:
    body = {"fields": [{"field": "city"}]}
    answer = await api.call("POST", f"{URL}/counts", body, **who)
    return {item["value"]: item["count"] for item in answer.json()["city"]}


# The search


async def test_a_suppressed_person_is_not_in_rows_totals_and_counts(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    cursor = (await api.rows({}))["cursor"]
    assert await suppress(index.kit, ASHA_EMAIL) == 1
    # Before the index changes, the last check removes the row. An old page also does not have it.
    assert await names(api) == ["Ravi Nair"]
    assert len((await api.rows({"cursor": cursor}))["rows"]) == 1
    # The entry and its place in the queue are one transaction.
    await index.copy()
    assert (await index.all()).keys() == {"Ravi Nair"}
    assert (await total(api), await cities(api)) == (1, {"Kochi": 1})
    assert (await api.rows({}))["total"] == 1
    # The status of the record stays, and a new index does not have it.
    assert len(await index.kit.people()) == 2
    await index.rebuild()
    assert (await index.all()).keys() == {"Ravi Nair"}


async def test_the_list_of_an_account_is_only_for_this_account(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    body = {"keys": [{"kind": "email", "value": " Asha.Rao@ACME.example "}]}
    answer = await api.call("POST", OWN, body, role="owner")
    assert answer.json() == {"added": 1, "already": 0}
    assert await names(api) == ["Ravi Nair"]
    assert await names(api, acc="b") == ["Asha Rao", "Ravi Nair"]
    await settle(index)
    assert (await total(api), await cities(api)) == (1, {"Kochi": 1})
    assert (await api.rows({}))["total"] == 1
    assert (await total(api, acc="b"), await cities(api, acc="b")) == (2, {"Kochi": 1, "Pune": 1})

    [mine] = (await api.call("GET", OWN)).json()["rows"]
    assert set(mine) == {"id", "kind", "created_by", "created_at"}
    # Staff who are a member of an account see only the list of that account.
    both = {"acc": "b", "role": "owner", "staff": "superadmin", "mfa": True}
    for who in ({"acc": "b", "role": "owner"}, both):
        assert (await api.call("GET", OWN, **who)).json()["rows"] == []
        find = await api.call("POST", f"{OWN}/find", body["keys"][0], **who)
        assert find.json() == []
        assert (await api.call("DELETE", f"{OWN}/{mine['id']}", **who)).status_code == 404
    assert (await api.call("POST", f"{OWN}/find", body["keys"][0])).json() == [mine]

    assert (await api.call("DELETE", f"{OWN}/{mine['id']}", role="admin")).status_code == 204
    await settle(index)
    assert (await total(api), await names(api)) == (2, ["Asha Rao", "Ravi Nair"])
    # The row stays, and the value can come back into the list.
    assert (await api.call("POST", OWN, body, role="owner")).json()["added"] == 1
    assert len(await index.kit.all("SELECT id FROM core.account_suppressions")) == 2


async def test_a_domain_hides_the_company_and_its_people(index: Index, api: Api) -> None:
    other = {"full_name": "Meera Das", "primary_email": "meera@acme.example"}
    await load(index, ASHA, RAVI, other, ASHA | {"full_name": "No Mail", "primary_email": ""})
    # The last person has no address, but works at the company.
    body = {"keys": [{"kind": "domain", "value": "https://www.acme.example/"}]}
    assert (await api.call("POST", OWN, body, role="owner")).status_code == 200
    for _ in range(2):
        assert await names(api) == ["Ravi Nair"]
        assert await names(api, "/v1/search/company") == ["Beta Ltd"]
        await settle(index)
    assert (await total(api), await total(api, "/v1/search/company")) == (1, 1)
    assert await total(api, acc="b") >= 3
    for value in ("gmail.com", "nonsense", "linkedin.com"):
        body = {"keys": [{"kind": "domain", "value": value}]}
        assert (await api.call("POST", OWN, body, role="owner")).status_code == 422


async def test_a_company_with_a_suppressed_value(index: Index, api: Api) -> None:
    await load(index, ASHA)
    [company] = await index.kit.companies()
    async with index.database.session(WORKER) as session:
        await session.execute(
            text(
                "UPDATE core.record_sources SET hashes = hashes || CAST(:digest AS bytea)"
                " WHERE record_id = :id"
            ),
            {"digest": index.kit.cipher.digest("phone", "+912226543210"), "id": company["id"]},
        )
        # The import writes each hash in both tables.
        await session.execute(
            text(
                "INSERT INTO core.record_hashes (digest, record_id, entity)"
                " VALUES (CAST(:digest AS bytea), :id, 'company')"
            ),
            {"digest": index.kit.cipher.digest("phone", "+912226543210"), "id": company["id"]},
        )
    await suppress(index.kit, "+91 22 2654 3210", kind="phone")
    await settle(index)
    assert await names(api, "/v1/search/company") == []
    assert await total(api, "/v1/search/company") == 0
    # The person stays, but without the company.
    [row] = (await api.rows({"columns": ["full_name", "company_name"]}))["rows"]
    assert row["values"] == {"full_name": "Asha Rao"}
    assert "company_name" not in (await index.all())["Asha Rao"]


async def test_an_error_of_the_check_gives_no_records(
    index: Index, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    await load(index, GOOD)
    await test_delivery.bill(index.kit)
    asha = str((await index.kit.people())[0]["id"])

    async def broken(*args: Any) -> Any:
        raise ConnectionError

    monkeypatch.setattr(entries, "find_entries", broken)
    body = {"entity": "person", "ids": [asha], "fields": [EMAIL], "key": "k1"}
    for path in (URL, "/v1/reveal", "/v1/price"):
        answer = await api.call("POST", path, {} if path == URL else body)
        assert answer.status_code == 500
        assert "rows" not in answer.text
    assert await index.kit.all("SELECT * FROM core.deliveries") == []
    charges = "SELECT * FROM core.credit_ledger WHERE kind = 'charge'"
    assert await index.kit.all(charges) == []


async def test_a_record_with_unknown_hashes_stays_out(index: Index, api: Api) -> None:
    """A source from before the lists has no hashes."""
    await load(index, ASHA | {"mobile_phone": "+919812345678"}, RAVI)
    await suppress(index.kit, RAVI["mobile_phone"], kind="phone")
    await run_as(index.kit.urls.superuser, "UPDATE core.record_sources SET hashes = NULL")
    assert await names(api) == []
    await index.rebuild()
    assert await index.all() == {}
    while await fill_hashes(index.database, index.kit.cipher, limit=1):
        pass
    await settle(index)
    # Both have the same number.
    assert await names(api) == []
    await load(index, RAVI | {"full_name": "Meera Das", "primary_email": "m@beta.example",
                              "mobile_phone": ""})  # fmt: skip
    assert await names(api) == ["Meera Das"]
    await run_as(index.kit.urls.superuser, "UPDATE core.record_sources SET hashes = NULL")
    await index.rebuild()
    await fill_hashes(index.database, index.kit.cipher)
    await settle(index)
    assert (await index.all()).keys() == {"Meera Das"}


async def test_a_record_without_a_source_stays_out(index: Index, api: Api) -> None:
    await load(index, ASHA)
    await run_as(index.kit.urls.superuser, "DELETE FROM core.record_sources")
    assert await names(api) == []


async def test_the_check_needs_an_account(kit: Kit) -> None:
    async with kit.database.session(WORKER) as session:
        with pytest.raises(ValueError, match="account"):
            await check.allowed(session, kit.cipher, "", Entity.person, [uuid.uuid4()])


# The price, the reveal and the export


async def test_one_of_two_emails_removes_the_full_merged_person(
    paid_api: test_delivery.Api,
) -> None:
    linked = {"full_name": "Asha Rao", "person_linkedin_url": f"{PROFILE}asha-rao"}
    kit = paid_api.kit
    await kit.load(GOOD, linked | {SECOND: HOME})
    before = await paid_api.ids()
    await kit.load(GOOD | linked)
    root = await paid_api.one()
    body = paid_api.body(root)
    assert (await paid_api.post("/v1/reveal", body)).json()["rows"]
    await suppress(kit, HOME)
    assert (await paid_api.price([root, *before]))["rows"] == []
    found = await paid_api.reveal([root, *before], [EMAIL, SECOND])
    assert (found["rows"], found["charged"], found["balance"]) == ([], 0, FREE - 1)
    # The answer of an earlier request also has no value now.
    assert (await paid_api.post("/v1/reveal", body)).json()["rows"] == []


async def test_a_value_that_is_not_visible_also_counts(paid_api: test_delivery.Api) -> None:
    linked = GOOD | {"person_linkedin_url": f"{PROFILE}asha-rao"}
    kit = paid_api.kit
    await kit.load(linked | {EMAIL: "old@acme.example"}, linked, date="2026-01-01")
    await kit.load(linked, date="2026-02-01")
    [person] = await kit.people()
    assert person[EMAIL] == ASHA_EMAIL
    await suppress(kit, "old@acme.example")
    assert (await paid_api.reveal(str(person["id"])))["rows"] == []


@pytest.mark.parametrize(
    ("stored", "country"),
    [
        ("+91 98123 45678", "India"),
        ("9812345678", ""),
        ("098123 45678", ""),
        ("919812345678", ""),
    ],
)
async def test_a_phone_number_in_each_form(
    paid_api: test_delivery.Api, stored: str, country: str
) -> None:
    await paid_api.kit.load(GOOD | {"mobile_phone": stored, "country": country})
    asha = await paid_api.one()
    assert (await paid_api.price(asha))["rows"]
    await suppress(paid_api.kit, "+919812345678", kind="phone")
    assert (await paid_api.price(asha))["rows"] == []


async def test_a_linkedin_address_and_a_role_address(paid_api: test_delivery.Api) -> None:
    kit = paid_api.kit
    await kit.load(
        GOOD | {"person_linkedin_url": f"{PROFILE}asha-rao"},
        GOOD | {"full_name": "Meera Das", EMAIL: "info@acme.example"},
    )
    await suppress(kit, "in.linkedin.com/in/Asha-Rao?x=1", kind="linkedin")
    await suppress(kit, "INFO@acme.example")
    assert (await paid_api.price(await paid_api.ids()))["rows"] == []


async def test_an_entry_between_the_price_and_the_export(paid_api: test_delivery.Api) -> None:
    await test_delivery.set_plan(paid_api.kit)
    await paid_api.kit.load(GOOD, test_delivery.RAVI)
    ids = [uuid.UUID(one) for one in await paid_api.ids()]
    assert (await paid_api.price([str(one) for one in ids], purpose="export"))["credits"] == 2
    await suppress(paid_api.kit, ASHA_EMAIL)
    priced = await export(paid_api, ids, [EMAIL])
    assert [item.credits for item in priced] == [1]
    assert await paid_api.charges() == [1]
    assert len(await paid_api.kit.all("SELECT * FROM core.deliveries")) == 1


async def test_an_entry_during_the_checks_of_an_export(paid_api: test_delivery.Api) -> None:
    await test_delivery.set_plan(paid_api.kit)
    shop = test_exports.Shop(paid_api)
    await shop.kit.load(*test_exports.people(2))

    async def enter() -> None:
        await suppress(shop.kit, "p000@acme.example")

    shop.checks.during = enter
    done = await shop.run()
    assert (done["delivered"], done["charged"], done["left_out"]) == (1, 1, {"removed": 1})
    [row] = await shop.table(done["id"])
    assert "p001@acme.example" in row.values()


async def test_an_export_of_a_search_uses_the_list_of_the_account(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    keys = {"keys": [{"kind": "email", "value": ASHA_EMAIL}]}
    assert (await api.call("POST", OWN, keys, role="owner")).status_code == 200
    await settle(index)
    body = {
        "entity": "person",
        "filters": {"all": []},
        "count": 10,
        "columns": ["full_name", EMAIL],
    }
    for account, records in (("a", 1), ("b", 2)):
        price = await api.call("POST", "/v1/exports/price", body, acc=account)
        assert price.json()["records"] == records, price.text


async def test_a_name_at_a_different_company_is_not_suppressed(
    paid_api: test_delivery.Api,
) -> None:
    other = {"company_name": "Zeta Ltd", "domain": "zeta.example", EMAIL: "asha@zeta.example"}
    await paid_api.kit.load(GOOD, GOOD | other)
    await suppress(paid_api.kit, ASHA_EMAIL)
    found = await paid_api.reveal(await paid_api.ids())
    assert [row["contacts"][EMAIL]["value"] for row in found["rows"]] == ["asha@zeta.example"]


async def test_the_list_of_an_account_stops_its_reveal(paid_api: test_delivery.Api) -> None:
    kit = paid_api.kit
    await kit.load(GOOD)
    asha = await paid_api.one()
    keys = hash_keys(kit.cipher, [Key(kind=Kind.email, value=ASHA_EMAIL)], ACCOUNT_KINDS).good
    owner = AccessContext("user-1", "b", None, None, False)
    async with kit.database.session(owner) as session:
        await suppression.suppress_own(session, owner, "b", keys)
    assert (await paid_api.reveal(asha))["charged"] == 1
    body = paid_api.body(asha)
    assert (await paid_api.post("/v1/reveal", body, acc="b")).json()["rows"] == []


# The import


async def test_a_file_with_a_suppressed_person_stores_only_hashes(index: Index, api: Api) -> None:
    # We do not have this person yet.
    assert await suppress(index.kit, ASHA_EMAIL) == 1
    linked = {"person_linkedin_url": f"{PROFILE}asha-rao", "mobile_phone": "+919812345678"}
    await load(index, ASHA | linked | {"secondary_email": HOME}, RAVI)
    # A later file has only the other address of the same person.
    await load(index, ASHA | {"primary_email": HOME, "city": "Goa"})
    [person] = await index.kit.all("SELECT * FROM core.people WHERE status <> 'active'")
    assert (person["status"], person["full_name"], person["contacts"]) == ("removed", None, None)
    assert person["attributes"] == {}
    for source in await index.kit.all("SELECT * FROM core.record_sources WHERE entity = 'person'"):
        if source["record_id"] == person["id"]:
            assert (source["fields"], source["contacts"], len(source["hashes"]) > 0) == (
                {}, None, True,
            )  # fmt: skip
    assert (await names(api), await total(api)) == (["Ravi Nair"], 1)


async def test_a_new_link_to_a_suppressed_value_removes_the_person(index: Index, api: Api) -> None:
    linked = {"person_linkedin_url": f"{PROFILE}asha-rao"}
    await suppress(index.kit, HOME)
    await load(index, ASHA | linked, date="2026-02-01")
    assert await total(api) == 1
    # The second address is older, so no visible value of the record changes.
    batch = await load(index, {"full_name": "Asha Rao", "primary_email": HOME} | linked,
                       date="2026-01-01")  # fmt: skip
    assert (await names(api), await total(api)) == ([], 0)
    await index.kit.undo(batch)
    await settle(index)
    assert (await names(api), await total(api)) == (["Asha Rao"], 1)


async def test_an_import_at_the_same_time_as_an_entry(index: Index) -> None:
    """The entry did not see the record, and the index did not see the entry."""
    await suppress(index.kit, ASHA_EMAIL)
    # As if the entry was not there at the time of the import and the copy.
    await run_as(
        index.kit.urls.superuser,
        "SET session_replication_role = replica",
        "CREATE TABLE core.aside AS SELECT * FROM core.suppressions",
        "DELETE FROM core.suppressions",
    )
    await load(index, ASHA)
    assert (await index.all()).keys() == {"Asha Rao"}
    await run_as(
        index.kit.urls.superuser,
        "SET session_replication_role = replica",
        "INSERT INTO core.suppressions OVERRIDING SYSTEM VALUE SELECT * FROM core.aside",
        "DROP TABLE core.aside",
    )
    await settle(index)
    assert await index.all() == {}


# The entries


async def test_the_same_request_makes_one_entry_for_each_source(kit: Kit) -> None:
    assert await suppress(kit, "+919812345678", "+91 98123-45678", kind="phone") == 1
    assert await suppress(kit, "+919812345678", kind="phone") == 0
    assert await suppress(kit, "+919812345678", kind="phone", source="legal") == 1
    assert len(await kit.all("SELECT id FROM core.suppressions WHERE main_id IS NULL")) == 2
    assert len(await kit.all("SELECT id FROM core.audit_log")) == 2


async def test_no_row_and_no_log_has_a_contact_value(
    index: Index, api: Api, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    await load(index, ASHA, RAVI)
    keys = [{"kind": "email", "value": ASHA_EMAIL}, {"kind": "phone", "value": "+919812345678"}]
    body = {"keys": keys, "source": "support", "reason": REASON}
    assert (await api.call("POST", ADMIN, body, **staff("support"))).json()["added"] == 2
    assert (await api.call("POST", OWN, {"keys": keys}, role="owner")).json()["added"] == 2
    bad = {"keys": [{"kind": "phone", "value": "981234567"}, {"kind": "domain", "value": "x.io"}]}
    answer = await api.call("POST", ADMIN, body | bad, **staff())
    assert (answer.status_code, sorted(answer.json()["error"]["fields"])) == (
        422, ["keys.0", "keys.1"],
    )  # fmt: skip
    for reason in ("From asha.rao@acme.example", "Call to 98123 45678 today"):
        answer = await api.call("POST", ADMIN, body | {"reason": reason}, **staff())
        assert answer.status_code == 422
        assert "asha" not in answer.text
    await settle(index)
    everything = caplog.text + str([vars(line) for line in caplog.records])
    for table in ("suppressions", "account_suppressions", "audit_log", "jobs", "index_queue"):
        rows = await index.kit.all(f"SELECT to_jsonb(t) AS row FROM core.{table} t")  # noqa: S608
        everything += json.dumps([row["row"] for row in rows])
    for value in ("asha", "9812345678", "981234567"):
        assert value not in everything.lower()


async def test_a_reversal_needs_a_second_person(index: Index, api: Api) -> None:
    await load(index, ASHA)
    await suppress(index.kit, ASHA_EMAIL)
    await suppress(index.kit, ASHA_EMAIL, source="legal")
    find = {"kind": "email", "value": ASHA_EMAIL}
    found = (await api.call("POST", f"{ADMIN}/find", find, **staff("support"))).json()
    assert [(row["source"], row["reversed"]) for row in found] == [
        ("legal", False), ("opt_out", False),
    ]  # fmt: skip
    for number, entry in enumerate(found):
        path = f"{ADMIN}/{entry['id']}/reverse"
        body = {"reason": "A verified request"}
        assert (await api.call("POST", path, body, **staff("support"))).status_code == 403
        reversal = (await api.call("POST", path, body, **staff())).json()
        assert (reversal["status"], reversal["apply_after"]) == ("waiting", None)
        assert (await api.call("POST", path, body, **staff())).status_code == 409
        approve = f"{ADMIN}/reversals/{reversal['id']}/approve"
        answer = await api.call("POST", approve, **staff())
        assert (answer.status_code, answer.json()["error"]["code"]) == (403, "second_person")
        await settle(index)
        # An entry of a different source still works.
        assert await names(api) == [], number
        who = staff(sub="staff-2")
        assert (await api.call("POST", approve, **who)).json()["status"] == "applied"
        assert (await api.call("POST", approve, **who)).status_code == 409
    await settle(index)
    assert (await names(api), await total(api)) == (["Asha Rao"], 1)
    # The old entries stay in the history, and a new request works again.
    rows = (await api.call("GET", ADMIN, **staff())).json()["rows"]
    assert [row["reversed"] for row in rows] == [True, True]
    assert await suppress(index.kit, ASHA_EMAIL) == 1
    assert await names(api) == []
    actions = [row["action"] for row in await index.kit.all("SELECT action FROM core.audit_log")]
    assert sorted(set(actions)) == [
        "suppression.add", "suppression.request_reversal", "suppression.reverse",
    ]  # fmt: skip


async def make_old(urls: DatabaseUrls, hours: float) -> None:
    await run_as(
        urls.superuser,
        "SET session_replication_role = replica",
        "UPDATE core.suppression_reversals SET"  # noqa: S608 - a number of the test
        f" created_at = created_at - interval '{hours} hours',"
        f" apply_after = apply_after - interval '{hours} hours'",
    )


async def test_the_only_superadmin_waits_24_hours(index: Index, api: Api) -> None:
    kit = index.kit
    await suppress(kit, "+919812345678", kind="phone")
    [entry] = (await api.call("GET", ADMIN, **staff())).json()["rows"]
    path, body = f"{ADMIN}/{entry['id']}/reverse", {"reason": "A verified request"}
    reversals = f"{ADMIN}/reversals"
    # Without the claim, and for a different role, there is no delay.
    for who in (staff(), staff("compliance", sole=True)):
        reversal = (await api.call("POST", path, body, **who)).json()
        assert reversal["apply_after"] is None
        answer = await api.call("POST", f"{reversals}/{reversal['id']}/cancel", **staff())
        assert answer.json()["status"] == "cancelled"
    alone = staff(sole=True)
    assert (await api.call("POST", path, body, **alone)).json()["apply_after"]
    # A second superadmin opens the page, and the delay stops.
    [row, *_] = (await api.call("GET", reversals, **staff(sub="staff-2"))).json()["rows"]
    assert row["apply_after"] is None
    await make_old(kit.urls, 25)
    assert await suppression.apply_due(kit.database) == 0
    await api.call("POST", f"{reversals}/{row['id']}/cancel", **staff())

    assert (await api.call("POST", path, body, **alone)).json()["apply_after"]
    await make_old(kit.urls, 23.9)
    assert await suppression.apply_due(kit.database) == 0
    await make_old(kit.urls, 0.2)
    assert await suppression.apply_due(kit.database) == 1
    # All forms of the number end together.
    open_rows = "SELECT id FROM core.suppressions WHERE reversal_id IS NULL"
    assert await kit.all(open_rows) == []


async def test_a_second_superadmin_stops_the_delay_with_the_first_page(
    index: Index, api: Api
) -> None:
    """Nobody must open the page of the reversals for this."""
    await suppress(index.kit, "+919812345678", kind="phone")
    [entry] = (await api.call("GET", ADMIN, **staff())).json()["rows"]
    path, body = f"{ADMIN}/{entry['id']}/reverse", {"reason": "A good request"}
    assert (await api.call("POST", path, body, **staff(sole=True))).json()["apply_after"]
    assert (await api.call("GET", "/v1/admin/overview", **staff(sub="staff-2"))).status_code == 200
    await make_old(index.kit.urls, 25)
    assert await suppression.apply_due(index.kit.database) == 0


async def test_the_search_for_records_waits_for_an_import(kit: Kit) -> None:
    """Else it can miss a person that an import writes at the same time."""
    await suppress(kit, ASHA_EMAIL)
    async with kit.database.session(WORKER) as importing:
        await importing.execute(LOCK)
        search = asyncio.create_task(suppression.match_new(kit.database))
        await asyncio.sleep(0.5)
        assert not search.done()
    assert await asyncio.wait_for(search, 10) == 1


@pytest.mark.parametrize("by", ["staff-1", "system:worker"])
async def test_the_database_needs_the_second_person(kit: Kit, by: str) -> None:
    await suppress(kit, ASHA_EMAIL)
    [entry] = await kit.all("SELECT id FROM core.suppressions")
    async with kit.database.session(STAFF) as session:
        await suppression.reverse(session, STAFF, entry["id"], REASON)
    with pytest.raises(DBAPIError, match="second_person"):
        async with kit.database.session(STAFF) as session:
            await session.execute(
                text(
                    "UPDATE core.suppression_reversals SET status = 'applied', decided_by = :by,"
                    " decided_at = now()"
                ),
                {"by": by},
            )
    with pytest.raises(DBAPIError, match="applied reversal"):
        async with kit.database.session(STAFF) as session:
            await session.execute(
                text(
                    "UPDATE core.suppressions SET reversal_id ="
                    " (SELECT id FROM core.suppression_reversals)"
                )
            )


async def test_nobody_can_delete_or_change_an_entry(kit: Kit) -> None:
    await suppress(kit, ASHA_EMAIL)
    for statement in (
        "DELETE FROM core.suppressions",
        "UPDATE core.suppressions SET digest = digest",
        "UPDATE core.account_suppressions SET digest = digest",
        "DELETE FROM core.account_suppressions",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with kit.database.session(STAFF) as session:
                await session.execute(text(statement))
    with pytest.raises(DBAPIError):
        await run_as(kit.urls.owner, "DELETE FROM core.suppressions")


async def test_who_can_change_the_lists(index: Index, api: Api) -> None:
    keys = {"keys": [{"kind": "email", "value": ASHA_EMAIL}]}
    body = keys | {"source": "legal", "reason": REASON}
    for who in ({}, {"role": "owner"}, staff("finance"), staff("operations"), staff(mfa=False)):
        assert (await api.call("POST", ADMIN, body, **who)).status_code == 403
        assert (await api.call("GET", ADMIN, **who)).status_code == 403
    for role in ("member", "billing"):
        assert (await api.call("POST", OWN, keys, role=role)).status_code == 403
    member = AccessContext("user-1", "a", None, None, False)
    await suppress(index.kit, ASHA_EMAIL)
    async with index.database.session(member) as session:
        assert (await session.execute(text("SELECT * FROM core.suppressions"))).all() == []


# A file


async def send(api: Api, data: bytes, **query: str) -> Any:
    headers = {"authorization": f"Bearer {sign(claims(**staff('compliance')))}"}
    values = {"source": "state_list", "reason": REASON} | query
    return await api.http.post(f"{ADMIN}/file", content=data, params=values, headers=headers)


async def test_a_file_with_all_kinds(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI, ASHA | {"full_name": "Meera Das", "primary_email": "m@a.example",
                                          "person_linkedin_url": f"{PROFILE}meera"})  # fmt: skip
    data = f'\ufeffvalue,note\n{ASHA_EMAIL},x\n\n"98123 45678"\n{PROFILE}meera\n{ASHA_EMAIL}\n'
    answer = await send(api, data.encode(), country="India")
    assert answer.json() == {"added": 3, "already": 1, "refused": 1, "refused_lines": [1]}
    await settle(index)
    assert (await names(api), await total(api)) == ([], 0)
    assert (await send(api, b"\xff\xfe\x00")).status_code == 422
    assert (await send(api, b"a@b.example", reason="to a@b.example")).status_code == 422


async def test_a_file_of_100_000_entries(index: Index, api: Api) -> None:
    await load(index, ASHA, RAVI)
    lines = [f"person{n}@company{n % 900}.example" for n in range(50_000)]
    lines += [f"+9198{n:08}" for n in range(10_000_000, 10_049_999)] + [ASHA_EMAIL]
    start = time.monotonic()
    answer = await send(api, "\n".join(lines).encode())
    loaded = time.monotonic() - start
    found = answer.json()
    assert found["added"] + found["refused"] == 100_000
    assert found["refused"] < 100
    assert await names(api) == ["Ravi Nair"]
    await settle(index)
    matched = time.monotonic() - start
    print(f"load {loaded:.1f} s, with the index {matched:.1f} s")
    assert loaded < 60
    assert (await total(api), await names(api)) == (1, ["Ravi Nair"])
    assert (await send(api, "\n".join(["a@b.example"] * 100_001).encode())).status_code == 422


async def test_the_worker_does_the_work(index: Index, monkeypatch: pytest.MonkeyPatch) -> None:
    await load(index, ASHA)
    await suppress(index.kit, ASHA_EMAIL)

    class Stop(BaseException):
        pass

    async def stop(seconds: float) -> None:
        raise Stop

    monkeypatch.setattr("prooflead.worker.asyncio.sleep", stop)
    with pytest.raises(Stop):
        await keep_suppression(index.database, index.kit.cipher)
    waiting = "SELECT id FROM core.suppressions WHERE matched_at IS NULL"
    assert await index.kit.all(waiting) == []


async def test_the_search_for_records_uses_an_index(kit: Kit) -> None:
    """With row security, PostgreSQL reads the full table for an operator that is not safe."""
    async with kit.database.session(WORKER) as session:
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        plan = await session.scalars(
            text(f"EXPLAIN {suppression._RECORDS.text}"), {"digests": [b"1", b"2"]}
        )
        assert "Seq Scan" not in "\n".join(plan)


async def test_the_search_table_follows_the_sources(kit: Kit) -> None:
    pairs = (
        "SELECT h.record_id, h.entity, h.digest FROM core.record_hashes h ORDER BY 1, 3",
        "SELECT DISTINCT record_id, entity, unnest(hashes) AS digest FROM core.record_sources"
        " ORDER BY 1, 3",
    )

    async def same() -> int:
        found, wanted = [await kit.all(one) for one in pairs]
        assert found == wanted
        return len(found)

    await kit.load(ASHA, RAVI)
    before = await same()
    second = await kit.load(ASHA | {EMAIL: "asha.second@acme.example"})
    assert await same() > before
    await kit.undo(second)
    assert await same() == before


def test_no_other_code_reads_the_records() -> None:
    """Only these files name the tables of the records. The check is the only one for a customer."""
    source = Path(check.__file__).parents[1]
    reads = re.compile(r"core\.(people|companies|record_sources|\{)")
    found = {
        str(path.relative_to(source))
        for path in source.rglob("*.py")
        if reads.search(path.read_text())
    }
    assert found == {
        "checks/mx.py",  # Only the domains of the companies.
        "companies/centres.py",  # Only the parents, for the mark of a company in the index.
        "companies/logos.py",  # Only the domain and the address of the logo.
        "companies/routes.py",  # Only IDs for a customer, before the check. All else is for staff.
        "companies/tree.py",  # Only the links between the companies.
        "control/check.py",
        "control/entries.py",  # Only the hashes.
        "control/gates.py",  # Only the signals of the market.
        "control/suppression.py",  # Only the hashes.
        "imports/load.py",
        "listaudit/service.py",  # Only IDs. The check examines them before a count.
        "reseal.py",  # Only the encrypted bytes. It gives back only counts.
        "search/copy.py",
        "signals/service.py",  # Only the domains of the companies.
    }
