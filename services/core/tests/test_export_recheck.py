"""A record that closes after its delivery does not go out in the file of the export."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
import test_credits
import test_delivery
import test_exports
import test_load
from conftest import run_as
from test_delivery import EMAIL, MOBILE, change
from test_exports import Shop, people
from test_gates import opened, set_gates
from test_suppression import suppress

from prooflead.control import check
from prooflead.control.gates import FieldClass
from prooflead.control.models import Gate, Gates
from prooflead.exports import run as work

kit = test_load.kit
clock = test_credits.clock
api = test_delivery.api
shop = test_exports.shop
FIRST, SECOND = "p000@acme.example", "p001@acme.example"
EMAILS_CLOSED = Gates(open=[Gate(country="IN", field_class=FieldClass.phone)])
Step = Callable[[], Awaitable[Any]]


async def stop_before_the_file(shop: Shop, monkeypatch: pytest.MonkeyPatch, step: Step) -> Any:
    """An export of two groups. The step comes after the delivery of the first group."""
    monkeypatch.setattr(work, "GROUP", 1)
    calls = 0
    real = shop.checks.check_all

    async def check_all(*given: Any, **more: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            await step()
        return await real(*given, **more)

    monkeypatch.setattr(shop.checks, "check_all", check_all)
    return await shop.run()


async def stored(shop: Shop, one: str) -> bytes:
    return shop.files.data[f"exports/{one}.csv"]


async def test_an_opt_out_after_the_first_group(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.kit.load(*people(2, country="India"))
    done = await stop_before_the_file(shop, monkeypatch, lambda: suppress(shop.kit, FIRST))
    assert (done["delivered"], done["charged"], done["left_out"]) == (1, 1, {"removed": 1})
    assert await shop.money() == (24, 0)
    assert [row["Primary email"] for row in await shop.table(done["id"])] == [SECOND]
    receipt = (await shop.get(f"/{done['id']}/receipt")).json()
    assert (receipt["delivered"], receipt["credits"]) == (1, 1)
    assert receipt["left_out"] == {"removed": 1}


async def test_a_class_that_closes_after_the_first_group(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person stays in the file without the email, and costs nothing."""
    await shop.kit.load(*people(2, country="India"))
    done = await stop_before_the_file(shop, monkeypatch, lambda: set_gates(shop.kit, EMAILS_CLOSED))
    assert (done["delivered"], done["charged"]) == (1, 0)
    assert await shop.money() == (25, 0)
    [row] = await shop.table(done["id"])
    assert (row["Full name"], row["Primary email"]) == ("Person 000", "")


async def test_an_opt_out_after_the_file(shop: Shop) -> None:
    await shop.kit.load(*people(2, country="India"))
    done = await shop.run()
    assert len(await shop.table(done["id"])) == 2
    await suppress(shop.kit, FIRST)
    for _ in range(2):
        assert [row["Primary email"] for row in await shop.table(done["id"])] == [SECOND]
    # Also the stored file and the stored values do not have the person now.
    assert FIRST.encode() not in await stored(shop, done["id"])
    rows = await shop.kit.all("SELECT content FROM core.export_rows ORDER BY position")
    assert [row["content"] is None for row in rows] == [True, False]
    # The receipt says what the account got at that time.
    assert (await shop.get(f"/{done['id']}/receipt")).json()["delivered"] == 2


async def test_an_opt_out_of_everybody_gives_an_empty_file(shop: Shop) -> None:
    await shop.kit.load(*people(1, country="India"))
    done = await shop.run()
    await suppress(shop.kit, FIRST)
    assert await shop.table(done["id"]) == []


async def test_a_market_that_closes_after_the_file(shop: Shop) -> None:
    first, second = people(2)
    await shop.kit.load(first | {"country": "India"}, second | {"country": "United States"})
    done = await shop.run()
    await set_gates(shop.kit, opened("US"))
    assert [row["Primary email"] for row in await shop.table(done["id"])] == [SECOND]


async def test_a_class_that_closes_after_the_file(shop: Shop) -> None:
    await shop.kit.load(*people(1, country="India", **{MOBILE: "+91 98123 45678"}))
    done = await shop.run(columns=["full_name", EMAIL, MOBILE])
    await set_gates(shop.kit, EMAILS_CLOSED)
    [row] = await shop.table(done["id"])
    assert "9812345678" in "".join(row.values())
    assert row["Primary email"] == ""
    assert FIRST.encode() not in await stored(shop, done["id"])


async def test_an_old_value_with_an_opt_out(shop: Shop) -> None:
    """The record lost the address, so only the value of the file leads to the entry."""
    await shop.kit.load(*people(1, country="India"))
    done = await shop.run()
    asha = await shop.api.one("Person 000")
    await change(shop.kit, asha, primary_email="new@acme.example")
    assert [row["Primary email"] for row in await shop.table(done["id"])] == [FIRST]
    await run_as(shop.kit.urls.superuser, "UPDATE core.record_sources SET hashes = '{}'")
    await suppress(shop.kit, FIRST)
    assert await shop.table(done["id"]) == []


async def test_no_file_goes_out_without_the_check(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.kit.load(*people(1, country="India"))
    done = await shop.run()

    async def broken(*args: Any, **more: Any) -> Any:
        raise ConnectionError

    monkeypatch.setattr(check, "group_hits", broken)
    answer = await shop.get(f"/{done['id']}/file")
    assert answer.status_code == 500
    assert FIRST not in answer.text


async def test_a_refused_buyer_gets_no_file(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    await shop.kit.load(*people(2, country="India"))
    refuse = opened("IN", "US", refused_buyers=["US"])
    one = await stop_before_the_file(shop, monkeypatch, lambda: set_gates(shop.kit, refuse))
    # The export ends, and it holds no credits.
    assert (one["status"], one["fault"]) == ("stopped", "country_refused")
    assert (one["delivered"], one["charged"]) == (0, 0)
    assert await shop.money() == (25, 0)


async def test_a_refused_buyer_cannot_read_an_old_file(shop: Shop) -> None:
    await shop.kit.load(*people(1, country="India"))
    done = await shop.run()
    await set_gates(shop.kit, opened("IN", "US", refused_buyers=["US"]))
    answer = await shop.get(f"/{done['id']}/file")
    assert (answer.status_code, answer.json()["error"]["code"]) == (403, "country_refused")


async def test_a_stop_after_the_return_gives_the_credits_one_time(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    await shop.kit.load(*people(2, country="India"))
    put = shop.files.put
    calls = 0

    async def fail(key: str, data: bytes) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError
        await put(key, data)

    monkeypatch.setattr(shop.files, "put", fail)
    with pytest.raises(ConnectionError):
        await stop_before_the_file(shop, monkeypatch, lambda: suppress(shop.kit, FIRST))
    [row] = await shop.kit.all("SELECT id FROM core.exports")
    await shop.work().run(uuid.UUID(str(row["id"])))
    assert await shop.money() == (24, 0)
    assert len(await shop.table(str(row["id"]))) == 1
