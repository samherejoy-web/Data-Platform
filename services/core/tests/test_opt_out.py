"""The opt-out page: a link by email, and one use of its token."""

import asyncio
import logging
import re
from typing import Any

import pytest
import test_credits
import test_delivery
import test_load
from conftest import run_as
from test_delivery import EMAIL, GOOD

URL = "/v1/opt-out"
PAGE = {"sub": "system:opt-out", "acc": None, "role": None}

kit = test_load.kit
clock = test_credits.clock
paid_api = test_delivery.api


async def ask(api: test_delivery.Api, email: str, **who: Any) -> Any:
    return await api.post(URL, {"email": email}, **(PAGE | who))


async def confirm(api: test_delivery.Api, token: str, **who: Any) -> Any:
    return await api.post(f"{URL}/confirm", {"token": token}, **(PAGE | who))


async def token_for(api: test_delivery.Api, email: str) -> str:
    answer = await ask(api, email)
    assert answer.status_code == 201, answer.text
    return str(answer.json()["token"])


async def entries(api: test_delivery.Api) -> list[Any]:
    return await api.kit.all("SELECT source, created_by FROM core.suppressions")


async def test_a_person_confirms_the_link_and_goes_away(paid_api: test_delivery.Api) -> None:
    await paid_api.kit.load(GOOD)
    ids = await paid_api.ids()
    token = await token_for(paid_api, f"  {GOOD[EMAIL].upper()} ")
    # Without the confirmation, a stranger cannot remove a person (F7-E03).
    assert len((await paid_api.price(ids))["rows"]) == 1
    assert await entries(paid_api) == []
    assert (await confirm(paid_api, token)).status_code == 204
    assert (await paid_api.price(ids))["rows"] == []
    [entry] = await entries(paid_api)
    assert tuple(entry.values()) == ("opt_out", "system:opt-out")
    audit = await paid_api.kit.all("SELECT action FROM core.audit_log")
    assert [row["action"] for row in audit] == ["suppression.add"]


async def test_the_answer_does_not_show_if_we_have_the_person(paid_api: test_delivery.Api) -> None:
    await paid_api.kit.load(GOOD)
    known, unknown = await ask(paid_api, GOOD[EMAIL]), await ask(paid_api, "no@body.example")
    assert (known.status_code, known.json().keys()) == (unknown.status_code, unknown.json().keys())
    # An address that we do not have also stays in the list (F7-E01).
    assert (await confirm(paid_api, unknown.json()["token"])).status_code == 204
    assert len(await entries(paid_api)) == 1


async def test_a_token_works_one_time(paid_api: test_delivery.Api) -> None:
    token = await token_for(paid_api, "a@b.example")
    answers = await asyncio.gather(*(confirm(paid_api, token) for _ in range(4)))
    assert sorted(answer.status_code for answer in answers) == [204, 410, 410, 410]
    # A second request for the same address is a new link, and no second entry (F7-E14).
    assert (await confirm(paid_api, await token_for(paid_api, "a@b.example"))).status_code == 204
    assert len(await entries(paid_api)) == 1
    for wrong in ("", "x", token[:-1], "ü" * 43):
        assert (await confirm(paid_api, wrong)).status_code in (410, 422)


async def test_a_token_works_for_48_hours(paid_api: test_delivery.Api) -> None:
    token = await token_for(paid_api, "a@b.example")
    move = "UPDATE core.opt_outs SET created_at = now() - interval '{} hours'"
    await run_as(paid_api.kit.urls.superuser, move.format("48.1"))
    answer = await confirm(paid_api, token)
    assert (answer.status_code, answer.json()["error"]["code"]) == (410, "link_ended")
    await run_as(paid_api.kit.urls.superuser, move.format("47.9"))
    assert (await confirm(paid_api, token)).status_code == 204


async def test_only_the_page_can_use_the_routes(paid_api: test_delivery.Api) -> None:
    token = await token_for(paid_api, "a@b.example")
    member = {"sub": "user-1", "acc": "a", "role": "owner"}
    alone = {"sub": "user-1"}
    boss = {"sub": "staff-1", "staff": "superadmin", "mfa": True}
    for who in (member, alone, boss):
        assert (await ask(paid_api, "a@b.example", **who)).status_code == 403
        assert (await confirm(paid_api, token, **who)).status_code == 403


async def test_no_row_and_no_log_has_the_address(
    paid_api: test_delivery.Api, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="prooflead")
    token = await token_for(paid_api, "secret.person@b.example")
    assert (await confirm(paid_api, token)).status_code == 204
    bad = await ask(paid_api, "secret.person@")
    assert bad.status_code == 422
    stored = str(
        [
            await paid_api.kit.all(f"SELECT * FROM core.{table}")  # noqa: S608 - fixed names
            for table in ("opt_outs", "suppressions", "audit_log")
        ]
    )
    for text in (stored, caplog.text, bad.text):
        assert not re.search("secret|" + re.escape(token), text)
