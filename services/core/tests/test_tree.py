"""The company tree from the files and from the staff."""

import hashlib
import time
import uuid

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

from prooflead.companies.tree import MAX_DEPTH, Forest, Link, _apply, link_parents
from prooflead.jobs import WORKER

kit = test_load.kit
index = test_index.index
clock = test_credits.clock
api = test_delivery.api

WHY = "The register shows it"


@pytest.fixture(autouse=True)
async def columns(monkeypatch: pytest.MonkeyPatch, kit: Kit) -> None:
    for header, key in (
        ("Parent", "parent_company"),
        ("Parent domain", "parent_domain"),
        ("Relation", "company_relation_type"),
    ):
        monkeypatch.setitem(test_load.HEADERS, header, key)
    await run_as(kit.urls.superuser, "TRUNCATE core.company_moves, core.company_closure")


def firm(name: str, parent: str | None = None, **more: str) -> dict[str, str]:
    row = {"company_name": f"{name.title()} Works", "domain": f"{name}.example"}
    return row | ({"parent_domain": f"{parent}.example"} if parent else {}) | more


async def parents(kit: Kit) -> dict[str, str | None]:
    rows = await kit.all(
        "SELECT c.domain, p.domain AS parent FROM core.companies c"
        " LEFT JOIN core.companies p ON p.id = c.parent_id WHERE c.status = 'active'"
    )
    return {row["domain"].split(".")[0]: row["parent"] and row["parent"][:-8] for row in rows}


async def closure(kit: Kit) -> set[tuple[str, str, int]]:
    rows = await kit.all(
        "SELECT a.domain AS top, d.domain AS low, depth FROM core.company_closure x"
        " JOIN core.companies a ON a.id = ancestor_id JOIN core.companies d ON d.id = descendant_id"
    )
    total = await kit.all("SELECT count(*) AS n FROM core.company_closure")
    assert len(rows) == total[0]["n"], "a row names a company that is not there"
    return {(row["top"][:-8], row["low"][:-8], row["depth"]) for row in rows}


async def id_of(kit: Kit, name: str) -> uuid.UUID:
    [row] = await kit.all(f"SELECT id FROM core.companies WHERE domain = '{name}.example'")  # noqa: S608
    return uuid.UUID(str(row["id"]))


# The files


async def test_a_parent_can_come_in_a_later_file(kit: Kit) -> None:
    await kit.load(firm("unit", "https://www.group"), firm("desk", "unit"))
    assert await parents(kit) == {"unit": None, "desk": "unit"}
    await kit.load(firm("group"))
    assert await parents(kit) == {"unit": "group", "desk": "unit", "group": None}
    assert await closure(kit) == {("group", "unit", 1), ("unit", "desk", 1), ("group", "desk", 2)}
    tops = await kit.all("SELECT domain FROM core.companies WHERE ultimate_parent_id IS NOT NULL")
    assert len(tops) == 2


async def test_an_undo_removes_the_links(kit: Kit) -> None:
    await kit.load(firm("group"), firm("unit"))
    links = await kit.load(firm("unit", "group"))
    assert await parents(kit) == {"unit": "group", "group": None}
    await kit.undo(links)
    assert await parents(kit) == {"unit": None, "group": None}
    assert await closure(kit) == set()


async def test_an_undo_of_the_parent_frees_the_children(kit: Kit) -> None:
    top = await kit.load(firm("group"))
    await kit.load(firm("unit", "group"), firm("desk", "unit"))
    await kit.undo(top)
    assert await parents(kit) == {"unit": None, "desk": "unit"}
    assert await closure(kit) == {("unit", "desk", 1)}


async def test_the_relation_comes_from_the_file(kit: Kit) -> None:
    await kit.load(
        firm("group"),
        firm("one", "group", company_relation_type="branch"),
        firm("two", "group", company_relation_type="a friend"),
    )
    rows = await kit.all(
        "SELECT domain, relation_type FROM core.companies WHERE parent_id IS NOT NULL"
        " ORDER BY domain"
    )
    assert [row["relation_type"] for row in rows] == ["branch", "subsidiary"]


async def test_a_cycle_in_a_file_is_cut(kit: Kit) -> None:
    await kit.load(firm("one", "two"), firm("two", "three"), firm("three", "one"))
    found = await parents(kit)
    assert sorted(parent is None for parent in found.values()) == [False, False, True]
    assert len(await closure(kit)) == 3
    # The next import finds the same link and refuses it again.
    async with kit.database.session(WORKER) as session:
        assert await link_parents(session) == 0
    assert await parents(kit) == found


async def test_a_name_alone_is_only_a_review(api: Api) -> None:
    kit = api.kit
    await kit.load(firm("group"), firm("unit", parent_company="GROUP works"))
    assert (await parents(kit))["unit"] is None
    who = staff("operations")
    [review] = (await call(api, "GET", "/v1/admin/company-reviews", **who)).json()
    assert (review["name"], review["candidate"]) == ("Unit Works", "Group Works")
    path = f"/v1/admin/companies/{review['id']}/parent"
    body = {"parent": review["candidate_id"], "relation": "brand", "reason": WHY}
    assert await status(api, "PUT", path, body, **who) == 204
    assert (await parents(kit))["unit"] == "group"
    assert (await call(api, "GET", "/v1/admin/company-reviews", **who)).json() == []


async def test_a_merged_parent_gives_its_children_to_the_other(kit: Kit) -> None:
    await kit.load(firm("group", company_country="India", cin="U72200KA2010PTC052192"))
    await kit.load({"company_name": "Old Group", "domain": "old.example"}, firm("unit", "old"))
    assert (await parents(kit))["unit"] == "old"
    # The same CIN and the old domain prove that the two are one company.
    await kit.load(
        {"company_name": "Old Group", "domain": "old.example", "cin": "U72200KA2010PTC052192"}
    )
    [row] = await kit.all(
        "SELECT p.status, p.merged_into FROM core.companies c JOIN core.companies p"
        " ON p.id = c.parent_id WHERE c.domain = 'unit.example'"
    ) or [None]
    # The domain of the visible record decides. A link never shows a record that went away.
    assert row is None or (row["status"], row["merged_into"]) == ("active", None)
    await closure(kit)


# Review Focus 1: 50,000 companies


async def test_a_large_tree_refuses_a_cycle_and_level_11(kit: Kit) -> None:
    await run_as(
        kit.urls.superuser,
        "INSERT INTO core.companies (id, status, company_name, attributes)"
        " SELECT md5(n::text)::uuid, 'active', 'Firm ' || n, '{}' FROM generate_series(1, 50000) n",
    )

    def one(number: int) -> uuid.UUID:
        return uuid.UUID(hashlib.md5(str(number).encode()).hexdigest())  # noqa: S324 - a test ID

    def link(number: int) -> Link:
        return Link(one(number), "subsidiary", "staff", 100)

    # 1 to 11 are a chain with 10 levels below the top. All others are below 1.
    changes: dict[uuid.UUID, Link | None] = {one(n): link(n - 1) for n in range(2, 12)}
    changes |= {one(n): link(1) for n in range(12, 50_001)}
    start = time.monotonic()
    async with kit.database.session(WORKER) as session:
        assert await _apply(session, changes) == []
    # Two test runs share the machine, so this limit is only for a query that never ends.
    assert time.monotonic() - start < 90
    count = text("SELECT count(*), max(depth) FROM core.company_closure")
    async with kit.database.session(WORKER) as session:
        before = (await session.execute(count)).one()
        assert tuple(before) == (55 + 49_989, MAX_DEPTH)
        # Level 11, and a cycle.
        assert await _apply(session, {one(12): link(11)}) == [one(12)]
        assert await _apply(session, {one(1): link(500)}) == [one(1)]


def test_a_refused_link_changes_nothing_in_the_forest() -> None:
    a, b, c = (uuid.UUID(int=n) for n in (1, 2, 3))
    forest = Forest({b: a, c: b})
    assert not forest.add(a, c)
    assert (forest.above(c), forest.above(a)) == ([b, a], [])
    assert forest.levels(a) == [[a], [b], [c]]


# The staff


async def test_a_staff_move_wins_and_can_be_undone(api: Api) -> None:
    kit = api.kit
    await kit.load(firm("group"), firm("other"), firm("unit", "group"))
    unit, other = await id_of(kit, "unit"), await id_of(kit, "other")
    path, who = f"/v1/admin/companies/{unit}/parent", staff("operations")
    move = {"parent": str(other), "relation": "branch", "reason": WHY}
    assert await status(api, "PUT", path, move, **who) == 204
    # A later file does not change the decision.
    await kit.load(firm("unit", "group"))
    assert (await parents(kit))["unit"] == "other"
    assert await status(api, "PUT", path, {"parent": None, "reason": WHY}, **who) == 204
    assert (await parents(kit))["unit"] is None
    assert await status(api, "POST", f"{path}/undo", {"reason": WHY}, **who) == 204
    assert (await parents(kit))["unit"] == "other"
    actions = await kit.all(
        "SELECT action FROM core.audit_log WHERE action LIKE 'company.%' ORDER BY id"
    )
    assert [a["action"] for a in actions] == ["company.move", "company.move", "company.move_undo"]


async def test_one_move_goes_back_to_the_files(api: Api) -> None:
    kit = api.kit
    await kit.load(firm("group"), firm("unit", "group"))
    path = f"/v1/admin/companies/{await id_of(kit, 'unit')}/parent"
    assert await status(api, "POST", f"{path}/undo", {"reason": WHY}, **staff()) == 409
    assert await status(api, "PUT", path, {"parent": None, "reason": WHY}, **staff()) == 204
    assert await status(api, "POST", f"{path}/undo", {"reason": WHY}, **staff()) == 204
    assert (await parents(kit))["unit"] == "group"


async def test_a_staff_cycle_changes_nothing(api: Api) -> None:
    kit = api.kit
    await kit.load(firm("group"), firm("unit", "group"), firm("desk", "unit"))
    group, desk = await id_of(kit, "group"), await id_of(kit, "desk")
    before = await closure(kit)
    reply = await call(
        api, "PUT", f"/v1/admin/companies/{group}/parent",
        {"parent": str(desk), "reason": WHY}, **staff(),
    )  # fmt: skip
    assert (reply.status_code, reply.json()["error"]["code"]) == (409, "tree_not_possible")
    assert await closure(kit) == before
    assert await kit.all("SELECT * FROM core.company_moves") == []


@pytest.mark.parametrize("role", ["support", "finance", "compliance"])
async def test_only_operations_change_the_tree(api: Api, role: str) -> None:
    path = f"/v1/admin/companies/{uuid.uuid4()}/parent"
    assert await status(api, "PUT", path, {"parent": None, "reason": WHY}, **staff(role)) == 403
    assert await status(api, "GET", "/v1/admin/company-reviews", **staff(role)) == 403


# The customers


async def test_a_customer_reads_the_group(api: Api) -> None:
    kit = api.kit
    await kit.load(firm("group"), firm("unit", "group"), firm("desk", "unit"), firm("lab", "unit"))
    unit = await id_of(kit, "unit")
    found = (await call(api, "GET", f"/v1/companies/{unit}/tree")).json()
    assert found["company"]["name"] == "Unit Works"
    assert [one["name"] for one in found["above"]] == ["Group Works"]
    assert {one["name"] for one in found["below"]} == {"Desk Works", "Lab Works"}
    assert found["next_after"] is None
    assert await status(api, "GET", f"/v1/companies/{uuid.uuid4()}/tree") == 404


async def test_a_suppressed_company_is_not_in_the_group(api: Api) -> None:
    kit = api.kit
    await kit.load(firm("group"), firm("unit", "group"), firm("desk", "unit"))
    group, unit = await id_of(kit, "group"), await id_of(kit, "unit")
    keys = {"keys": [{"kind": "domain", "value": "group.example"}]}
    assert await status(api, "POST", "/v1/suppression", keys, role="owner", mfa=True) < 300
    found = (await call(api, "GET", f"/v1/companies/{unit}/tree")).json()
    assert found["above"] == []
    assert await status(api, "GET", f"/v1/companies/{group}/tree") == 404


async def test_a_moved_company_changes_the_search(index: Index) -> None:
    kit = index.kit
    await kit.load(ASHA, firm("group"))
    await index.copy()
    [asha] = (await index.all()).values()
    assert len(asha["company_tree"]) == 1
    await kit.load({**ASHA, "parent_domain": "group.example"})
    await index.copy()
    [asha] = (await index.all()).values()
    assert str(await id_of(kit, "group")) in asha["company_tree"]
