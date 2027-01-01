"""What a key of the public API can do. The HTTP routes and the MCP server both use `Work`.

Each call goes through `Work._counted`, so that no path misses the limits of the key.
"""

import unicodedata
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from prooflead.api import keys
from prooflead.api.keys import ApiKey, ScopeName
from prooflead.companies.routes import read_tree
from prooflead.credits import service as credits
from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.delivery import reveal as delivery
from prooflead.delivery.models import REVEAL_LIMIT, FieldKey, PriceIn, RevealIn
from prooflead.delivery.service import allowed_fields, find_field
from prooflead.errors import ApiError
from prooflead.exports.models import ExportIn, ExportPriceIn, Format
from prooflead.exports.routes import exports_of, read_file, selector
from prooflead.fields.models import Entity
from prooflead.rates.models import Count
from prooflead.search.filters import Group, Op, Rule
from prooflead.search.routes import measured, open_search
from prooflead.search.service import (
    Search,
    SearchBody,
    SearchField,
    SearchRow,
    field_out,
    usable_fields,
)

# How long a program can keep an answer before it must read the record again.
VALID_HOURS = 24
MAX_TEXT = 500
MIN_WORD = 2
OnceKey = Annotated[str, StringConstraints(pattern=r"^[!-~]{1,150}$")]
_COLUMNS = {
    Entity.person: ("full_name", "title", "company_name", "city", "country"),
    Entity.company: ("company_name", "domain", "industry", "company_city", "company_country"),
}
# The scripts of India need these two to join letters or keep them apart.
_JOINERS = "\u200c\u200d"


class SearchIn(SearchBody):
    """Give one or more filters with a word, for example a title, a city or a company."""

    entity: Entity = Entity.person
    # Rows without the names of the columns. This saves tokens of a model.
    compact: bool = False


class ContactsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity: Entity = Entity.person
    ids: list[uuid.UUID] = Field(min_length=1, max_length=REVEAL_LIMIT)
    fields: list[FieldKey] = Field(min_length=1, max_length=100)
    allow_unknown: bool = False
    max_credits: Count | None = None
    # Gives the price, and changes nothing.
    dry_run: bool = False


class ExportOrder(ExportPriceIn):
    format: Format = Format.csv
    # The export needs it. A dry run gives the value for it.
    max_credits: Count | None = None
    dry_run: bool = False


class _Call:
    """What a call gave. The caller sets the numbers before the end of the call."""

    records = 0
    credits = 0


def clean(value: Any) -> Any:
    """Text of a record is data from outside. It has no hidden characters and a maximum length."""
    if isinstance(value, str):
        kept = (
            one
            for one in value.replace("\n", " ").replace("\t", " ")
            if one in _JOINERS or not unicodedata.category(one).startswith("C")
        )
        return "".join(kept)[:MAX_TEXT]
    if isinstance(value, Mapping):
        return {key: clean(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [clean(item) for item in value]
    return value


def _times() -> dict[str, str]:
    now = datetime.now(UTC)
    return {
        "retrieved_at": now.isoformat(),
        "valid_until": (now + timedelta(hours=VALID_HOURS)).isoformat(),
    }


def _is_real(node: Rule | Group) -> bool:
    """True if this part makes the result smaller with a word or an ID."""
    if isinstance(node, Rule):
        words = [value.strip() for value in node.values]
        return (
            not node.exclude
            and node.op in (Op.is_, Op.contains, Op.phrase, Op.starts_with)
            and bool(words)
            and all(len(word) >= MIN_WORD for word in words)
        )
    if any(_is_real(one) for one in node.all or []):
        return True
    return bool(node.any) and all(_is_real(one) for one in node.any or [])


def need_filter(filters: Group) -> None:
    if not _is_real(filters):
        raise ApiError(
            422,
            "filter_needed",
            "Add a filter with a word of two or more characters, for example a title, a city or"
            " a company. `/api/v1/fields` has all fields and operators.",
        )


class Work:
    """The work of one key in one request."""

    def __init__(self, request: Request, key: ApiKey) -> None:
        self.request, self.key, self.ctx = request, key, key.context
        self.database: Database = request.app.state.database

    @property
    def _cipher(self) -> ContactCipher:
        cipher: ContactCipher | None = self.request.app.state.cipher
        if cipher is None:
            raise ApiError(503, "keys_missing", "The server has no keys for contact values.")
        return cipher

    @asynccontextmanager
    async def _counted(
        self, action: str, scope: ScopeName | None = None, records: int = 0, query: Any = None
    ) -> AsyncIterator[_Call]:
        if scope is not None:
            self.key.need(scope)
        number = await keys.admit(
            self.database, self._cipher, self.key, action, records, query,
            keys.network(self.request),
        )  # fmt: skip
        call = _Call()
        status = 500
        try:
            yield call
            status = 200
        except ApiError as error:
            status = error.status
            raise
        finally:
            if status != 200:
                call.records = call.credits = 0
            await keys.finish(self.database, number, call.records, call.credits, status)

    async def credits(self) -> dict[str, Any]:
        async with self._counted("credits"), self.database.session(self.ctx) as session:
            balance = await credits.balance(session, self.key.account)
            now = await credits.clock(session)
            limit, used = await credits.member_use(session, self.key.account, self.ctx.user_id, now)
        return {
            "available": balance.available,
            "next_expiry": balance.next_expiry,
            "daily_limit": limit,
            "used_today": used,
            "scopes": sorted(self.key.scopes),
        }

    async def fields(self, entity: Entity) -> list[SearchField]:
        async with self._counted("fields"), self.database.session(self.ctx) as session:
            given = await allowed_fields(session, self.key.account, entity)
            return [
                field_out(field, find_field(given, field.key))
                for field in await usable_fields(session, entity)
            ]

    async def _search(self, entity: Entity) -> Search:
        return await open_search(entity, self.request, self.ctx)

    async def search(self, body: SearchIn, action: str = "search") -> dict[str, Any]:
        self.key.need(ScopeName.search)
        need_filter(body.filters)
        query = body.model_dump(mode="json", exclude={"compact"})
        async with self._counted(action, ScopeName.search, body.size, query) as call:
            search = await self._search(body.entity)
            columns = body.columns or [
                one for one in _COLUMNS[body.entity] if one in search.columns
            ]
            plain = SearchBody.model_validate(
                body.model_dump(exclude={"entity", "compact"}) | {"columns": columns}
            )
            async with measured("api", body.filters) as size:
                found = await search.rows(plain)
                size["found"] = found.total
            call.records = len(found.rows)
        answer = {"total": found.total, "exact": found.exact, "cursor": found.cursor} | _times()
        if body.compact:
            rows: list[Any] = [
                [str(row.id), row.company_id and str(row.company_id)]
                + [clean(row.values.get(one)) for one in columns]
                for row in found.rows
            ]
            return answer | {"columns": ["id", "company_id", *columns], "rows": rows}
        return answer | {"rows": [self._row(row) for row in found.rows]}

    @staticmethod
    def _row(row: SearchRow) -> dict[str, Any]:
        return {
            "id": row.id,
            "company_id": row.company_id,
            "values": clean(row.values),
            "centre": row.centre,
        }

    async def read(
        self, entity: Entity, one: uuid.UUID, columns: Iterable[str] | None = None
    ) -> dict[str, Any]:
        """One record with masks. It costs no credits."""
        action = "contact" if entity == Entity.person else "company"
        async with self._counted(action, ScopeName.search, 1) as call:
            search = await self._search(entity)
            wanted = [one for one in columns or search.columns if one in search.columns]
            rows = await search.read([one], wanted)
            if not rows:
                raise ApiError(404, "not_found", "There is no record with this ID.")
            call.records = 1
        return self._row(rows[0]) | _times()

    async def tree(self, company: uuid.UUID, after: uuid.UUID) -> dict[str, Any]:
        async with self._counted("tree", ScopeName.search, 100) as call:
            found = await read_tree(company, self.request, self.ctx, after)
            call.records = 1 + len(found.above) + len(found.below)
        result: dict[str, Any] = clean(found.model_dump(mode="json"))
        return result | _times()

    async def price(self, body: ContactsIn) -> dict[str, Any]:
        """The price of a reveal now. It changes nothing."""
        async with self._counted("price", ScopeName.reveal):
            asked = PriceIn(
                entity=body.entity,
                ids=body.ids,
                fields=body.fields,
                allow_unknown=body.allow_unknown,
            )
            async with self.database.session(self.ctx) as session:
                found = await delivery.price(session, self._cipher, self.key.account, asked)
        return {"dry_run": True} | found.model_dump(mode="json")

    async def reveal(self, body: ContactsIn, once: str) -> dict[str, Any]:
        async with self._counted("reveal", ScopeName.reveal, len(body.ids)) as call:
            asked = RevealIn(
                entity=body.entity,
                ids=body.ids,
                fields=body.fields,
                allow_unknown=body.allow_unknown,
                max_credits=body.max_credits,
                key=self._once(once),
            )
            async with self.database.session(self.ctx) as session:
                found = await delivery.reveal(session, self._cipher, self.ctx, asked)
            call.records, call.credits = len(found.rows), found.charged
        result: dict[str, Any] = clean(found.model_dump(mode="json"))
        return {"dry_run": False} | result | _times()

    def _once(self, once: str) -> str:
        """Two keys of an account can use the same text without an effect on each other."""
        return f"{self.key.id}:{once}"

    async def export_price(self, body: ExportOrder) -> dict[str, Any]:
        self._check_export(body)
        async with self._counted("price", ScopeName.export):
            asked = ExportPriceIn.model_validate(
                body.model_dump(exclude={"format", "max_credits", "dry_run"})
            )
            exports = exports_of(self.request, self.ctx)
            found = await exports.price(asked, selector(self.request, self.ctx))
        return {"dry_run": True} | found.model_dump(mode="json")

    async def export(self, body: ExportOrder, once: str) -> dict[str, Any]:
        self._check_export(body)
        if body.max_credits is None:
            faults = {"max_credits": "This field is required."}
            raise ApiError(422, "invalid_request", "The request is not valid.", faults)
        records = len(body.ids) if body.ids is not None else body.count or 0
        async with self._counted("export", ScopeName.export, records) as call:
            order = ExportIn.model_validate(
                body.model_dump(exclude={"dry_run"}) | {"key": self._once(once)}
            )
            exports = exports_of(self.request, self.ctx)
            made = await exports.create(order, selector(self.request, self.ctx))
            # The export holds the highest price. The ledger has the real one.
            call.records, call.credits = made.total, made.max_credits
        return made.model_dump(mode="json")

    def _check_export(self, body: ExportOrder) -> None:
        self.key.need(ScopeName.export)
        if body.filters is not None:
            need_filter(body.filters)

    async def export_state(self, one: uuid.UUID) -> dict[str, Any]:
        async with self._counted("export_state", ScopeName.export):
            return (await exports_of(self.request, self.ctx).one(one)).model_dump(mode="json")

    async def export_file(self, one: uuid.UUID) -> Response:
        async with self._counted("export_file", ScopeName.export):
            return await read_file(one, exports_of(self.request, self.ctx), self.request)
