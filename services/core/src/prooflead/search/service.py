"""Runs a search. OpenSearch finds the IDs, and PostgreSQL gives the values of the page."""

import asyncio
import base64
import hmac
import json
import re
import time
import unicodedata
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal, NamedTuple

import phonenumbers
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.companies.logos import keys_of
from prooflead.control import check, gates
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.fields.models import Entity, FieldDef, FieldType, Storage, is_hidden
from prooflead.jobs import WORKER
from prooflead.plans.service import active_catalog, active_plan, plan_at_least
from prooflead.search.client import SearchClient, SearchRefused
from prooflead.search.copy import active_fields, alias
from prooflead.search.filters import CENTRE, Group, Op, Rule, can_filter, operators, problems
from prooflead.search.mapping import HIDDEN_FOR, MARKET, MARKET_SIZE
from prooflead.search.query import MATCHED, to_query

RESULT_LIMIT = 10_000
# All searches in this time use one snapshot, because a server can keep only some hundreds.
SNAPSHOT_SECONDS = 20
SNAPSHOT_LIFE = "10m"
# The server can keep only some hundreds of snapshots, so nobody can use one for a longer time.
CURSOR_SECONDS = 15 * 60
COUNT_VALUES = 50
HIDDEN = "•••"
_DEFAULT_SORT = {
    Entity.person: (("seniority_rank", False), ("full_name", False)),
    Entity.company: (("employee_count", True), ("company_name", False)),
}

FieldKey = Annotated[str, StringConstraints(max_length=100)]


# The most results that one request of `ids` reads.
_IDS_AT_ONCE = 5000


class Sort(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: FieldKey
    descending: bool = False


class SearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filters: Group = Group()
    columns: list[FieldKey] = Field(default=[], max_length=100)
    sort: list[Sort] = Field(default=[], max_length=3)
    size: Literal[25, 50, 100] = 25
    page: int = Field(default=1, ge=1, le=RESULT_LIMIT)
    # From the first page. It keeps the rows at their places while an import runs.
    cursor: Annotated[str, StringConstraints(max_length=10_000)] | None = None


class SearchRow(BaseModel):
    id: uuid.UUID
    company_id: uuid.UUID | None
    values: dict[str, Any]
    # The fields in which a word search found the words.
    matched: list[str]
    # The company is a global centre: `in_house` or `service_company`.
    centre: str | None = None
    # The name of the image at `/v1/logos/`.
    logo: str | None = None


class SearchResult(BaseModel):
    rows: list[SearchRow]
    total: int
    exact: bool
    cursor: str


class CountField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: FieldKey
    starts_with: Annotated[str, StringConstraints(max_length=100)] = ""


class CountsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filters: Group = Group()
    fields: list[CountField] = Field(min_length=1, max_length=10)


class ValueCount(BaseModel):
    value: str
    count: int
    exact: bool


class TotalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filters: Group = Group()


class SearchField(BaseModel):
    """A field that the account can use."""

    key: str
    label: str
    entity: Entity
    type: FieldType
    group: str
    sortable: bool
    visible: bool
    # What the plan can get. The free plan shows that a phone number exists, but not the number.
    can_reveal: bool
    can_export: bool
    operators: list[Op]


def _expired() -> ApiError:
    return ApiError(410, "search_expired", "Run the search again.")


def _invalid(faults: dict[str, str]) -> ApiError:
    return ApiError(422, "invalid_request", "The request is not valid.", faults)


async def usable_fields(session: AsyncSession, entity: Entity) -> list[FieldDef]:
    """The fields that the account of the session can use. A person has the company fields too."""
    account = await session.scalar(text("SELECT current_setting('app.account_id', true)"))
    plan = (await active_plan(session, account or "")).key
    plans = (await active_catalog(session)).plans
    return sorted(
        (
            field
            for field in await active_fields(session)
            if (field.entity == entity or entity == Entity.person)
            and plan_at_least(plans, plan, field.min_plan)
        ),
        key=lambda field: (field.entity != entity, field.position, field.key),
    )


def field_out(field: FieldDef, given: FieldDef | None) -> SearchField:
    """`given` is the field that the plan gives for this field, or None."""
    return SearchField(
        key=field.key,
        label=field.label,
        entity=Entity(field.entity),
        type=FieldType(field.type),
        group=field.group_name,
        sortable=field.sortable and not is_hidden(field.key, field.type),
        visible=field.visible,
        can_reveal=given is not None,
        can_export=given is not None and given.exportable,
        operators=list(operators(field)) if can_filter(field) else [],
    )


def mask(kind: str, value: str) -> str:
    """A form that shows no contact value. Its length does not show the real length."""
    if kind == FieldType.email:
        name, _, domain = value.rpartition("@")
        return f"{name[:1]}{HIDDEN}@{domain}" if name else HIDDEN
    try:
        return f"+{phonenumbers.parse(value).country_code} {HIDDEN}"
    except phonenumbers.NumberParseException:
        return HIDDEN


class Snapshot(NamedTuple):
    made: int
    name: str


class Snapshots:
    """A shared point in time for each index."""

    def __init__(self, client: SearchClient) -> None:
        self._client = client
        self._found: dict[Entity, Snapshot] = {}
        self._locks: defaultdict[Entity, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def get(self, entity: Entity) -> Snapshot:
        # Without the lock, all searches that wait make their own snapshot.
        async with self._locks[entity]:
            found = self._found.get(entity)
            if found and time.time() - found.made < SNAPSHOT_SECONDS:
                return found
            index = alias(self._client, entity)
            answer = await self._client.request(
                "POST", f"/{index}/_search/point_in_time?keep_alive={SNAPSHOT_LIFE}"
            )
            self._found[entity] = Snapshot(int(time.time()), str(answer["pit_id"]))
            return self._found[entity]

    def forget(self, entity: Entity, name: str) -> None:
        """The next search makes a new snapshot, if `name` is the present one."""
        found = self._found.get(entity)
        if found and found.name == name:
            del self._found[entity]


# OpenSearch puts its own names, such as `doc_count` and sometimes `meta`, next to our fields.
_COUNT = "field:"

# Latin letters that Unicode does not split into a letter and a mark.
_LETTERS = str.maketrans(
    {"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "đ": "d", "ð": "d", "ł": "l", "þ": "th",
     "\u0131": "i", "ħ": "h", "ŧ": "t", "ŋ": "n"}
)  # fmt: skip


def _folded(value: str) -> str:
    """The same change that the filters `lowercase` and `asciifolding` make in the index.

    Only Latin letters lose their marks. In Hindi and Tamil, the marks are a part of the word.
    """
    result = []
    for char in unicodedata.normalize("NFC", value).lower().translate(_LETTERS):
        base = "".join(
            one for one in unicodedata.normalize("NFKD", char) if not unicodedata.combining(one)
        )
        result.append(base if base.isascii() and base else char)
    return "".join(result)


def _literal(value: str) -> str:
    """The value as a pattern of Lucene that finds only the value."""
    return re.sub(r"([^\w\s])", r"\\\1", value)


def _rounded(count: int) -> int:
    if count <= RESULT_LIMIT:
        return count
    unit = int(10 ** (len(str(count)) - 2))
    return count // unit * unit


class Search:
    """The search of one account."""

    def __init__(
        self,
        database: Database,
        client: SearchClient,
        snapshots: Snapshots,
        cipher: ContactCipher,
        ctx: AccessContext,
        entity: Entity,
        fields: Sequence[FieldDef],
    ) -> None:
        self._database = database
        self._client = client
        self._snapshots = snapshots
        self._cipher = cipher
        self._ctx = ctx
        self._entity = entity
        self._fields = fields
        self._keys = {field.key: field for field in fields}

    async def rows(self, body: SearchBody) -> SearchResult:
        faults = problems(body.filters, self._fields)
        for number, key in enumerate(body.columns):
            if key not in self._keys or not self._keys[key].visible:
                faults[f"columns.{number}"] = "This field is not a column."
        for number, sort in enumerate(body.sort):
            if sort.field not in self._keys or not self._can_sort(sort.field):
                faults[f"sort.{number}.field"] = "This field cannot sort."
        if body.page * body.size > RESULT_LIMIT:
            faults["page"] = f"Only the first {RESULT_LIMIT:,} results have pages. Add a filter."
        if faults:
            raise _invalid(faults)
        given = self._open(body.cursor) if body.cursor else None
        snapshot = given or await self._snapshots.get(self._entity)
        query = {
            "query": self._query(body.filters, await self._open_markets()),
            "sort": self._sort(body.sort),
            "from": (body.page - 1) * body.size,
            "size": body.size,
            "track_total_hits": RESULT_LIMIT,
            "_source": False,
            "fields": [CENTRE],
        }
        try:
            found = await self._hits(query, snapshot)
        except SearchRefused as error:
            if error.status != 404:
                raise
            # OpenSearch started again, a rebuild removed the index, or the page is old.
            self._snapshots.forget(self._entity, snapshot.name)
            if given:
                raise _expired() from None
            snapshot = await self._snapshots.get(self._entity)
            found = await self._hits(query, snapshot)
        return SearchResult(
            rows=await self._values(found["hits"], body.columns),
            total=found["total"]["value"],
            exact=found["total"]["relation"] == "eq",
            cursor=self._seal(snapshot),
        )

    async def _open_markets(self) -> list[dict[str, Any]]:
        """The condition for the markets that are open now. A company needs none.

        An index of an older form has no markets, so it shows no person until its rebuild ends.
        """
        async with self._database.session(WORKER) as session:
            now, plan = await gates.for_account(session, str(self._ctx.account_id or ""))
        if self._entity == Entity.company:
            return []
        parts = [
            {"terms_set": {MARKET: {"terms": one, "minimum_should_match_field": MARKET_SIZE}}}
            for one in gates.open_sets(now, plan)
        ]
        return [{"bool": {"should": parts, "minimum_should_match": 1}} if parts
                else {"match_none": {}}]  # fmt: skip

    def _query(self, filters: Group, markets: list[dict[str, Any]]) -> dict[str, Any]:
        """The filters, without closed markets and the records in the list of the account.

        So the rows, the totals and the counts all leave out the same records.
        """
        mine = {"term": {HIDDEN_FOR: str(self._ctx.account_id)}}
        return {"bool": {"filter": [to_query(filters, self._fields), *markets], "must_not": [mine]}}

    async def ids(self, filters: Group, sort: Sequence[Sort], count: int) -> list[uuid.UUID]:
        """The IDs of the first results, in the order of the page. It can read above the pages."""
        faults = problems(filters, self._fields)
        for number, item in enumerate(sort):
            if item.field not in self._keys or not self._can_sort(item.field):
                faults[f"sort.{number}.field"] = "This field cannot sort."
        if faults:
            raise _invalid(faults)
        snapshot = await self._snapshots.get(self._entity)
        query: dict[str, Any] = {
            "query": self._query(filters, await self._open_markets()),
            "sort": self._sort(sort),
            "track_total_hits": False,
            "_source": False,
        }
        found: list[uuid.UUID] = []
        while len(found) < count:
            size = min(count - len(found), _IDS_AT_ONCE)
            try:
                hits = (await self._hits(query | {"size": size}, snapshot))["hits"]
            except SearchRefused as error:
                if error.status == 404:
                    self._snapshots.forget(self._entity, snapshot.name)
                    raise _expired() from None
                raise
            found += [uuid.UUID(hit["_id"]) for hit in hits]
            if len(hits) < size:
                break
            query["search_after"] = hits[-1]["sort"]
        return found

    async def read(self, ids: Sequence[uuid.UUID], columns: Sequence[str]) -> list[SearchRow]:
        """These records with masks. A record that the account cannot get is not in the result."""
        return await self._values([{"_id": str(one)} for one in ids], columns)

    @property
    def columns(self) -> list[str]:
        """All fields of the entity that can be a column."""
        return [f.key for f in self._fields if f.visible and f.entity == self._entity]

    async def _hits(self, query: dict[str, Any], snapshot: Snapshot) -> dict[str, Any]:
        body = query | {"pit": {"id": snapshot.name, "keep_alive": SNAPSHOT_LIFE}}
        found: dict[str, Any] = (await self._client.request("POST", "/_search", body))["hits"]
        return found

    def _can_sort(self, key: str) -> bool:
        return self._keys[key].sortable and not is_hidden(key, self._keys[key].type)

    def _sort(self, wanted: Sequence[Sort]) -> list[dict[str, Any]]:
        chosen = [(sort.field, sort.descending) for sort in wanted] or [
            (key, down)
            for key, down in _DEFAULT_SORT[self._entity]
            if key in self._keys and self._can_sort(key)
        ]
        kinds = {FieldType.integer: "long", FieldType.decimal: "double", FieldType.date: "date"}
        result: list[dict[str, Any]] = [
            {
                key: {
                    "order": "desc" if down else "asc",
                    "missing": "_last",
                    # A new field can be missing in the index for some seconds.
                    "unmapped_type": kinds.get(FieldType(self._keys[key].type), "keyword"),
                }
            }
            for key, down in dict(chosen).items()
        ]
        # The ID makes the order the same each time.
        return [*result, {"id": {"order": "asc"}}]

    async def _values(
        self, hits: Sequence[dict[str, Any]], columns: Sequence[str]
    ) -> list[SearchRow]:
        ids = [uuid.UUID(hit["_id"]) for hit in hits]
        account = str(self._ctx.account_id or "")
        async with self._database.session(WORKER) as session:
            records = await check.allowed(session, self._cipher, account, self._entity, ids)
            companies: dict[uuid.UUID, Mapping[str, Any]] = {}
            if self._entity == Entity.person:
                wanted = {row["company_id"] for row in records.values() if row["company_id"]}
                companies = await check.allowed(
                    session, self._cipher, account, Entity.company, list(wanted)
                )
            domains = {
                row["domain"]
                for row in [*records.values(), *companies.values()]
                if row.get("domain")
            }
            logos = await keys_of(session, domains)
        rows = []
        for hit, key in zip(hits, ids, strict=True):
            record = records.get(key)
            if record is None:
                continue  # Somebody removed or suppressed it after the snapshot.
            company = record if self._entity == Entity.company else None
            company = company or companies.get(record.get("company_id") or uuid.UUID(int=0))
            rows.append(
                SearchRow(
                    id=key,
                    company_id=company["id"] if company else None,
                    values=self._columns(columns, record, company),
                    centre=(hit.get("fields", {}).get(CENTRE) or [None])[0],
                    logo=logos.get(company["domain"]) if company else None,
                    matched=sorted(
                        {
                            name.removeprefix(MATCHED)
                            for name in hit.get("matched_queries", [])
                            if name.startswith(MATCHED)
                        }
                    ),
                )
            )
        return rows

    def _columns(
        self,
        columns: Sequence[str],
        record: Mapping[str, Any],
        company: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        opened: dict[int, dict[str, Any]] = {}
        values: dict[str, Any] = {}
        for key in columns:
            field = self._keys[key]
            row = company if field.entity == Entity.company else record
            if row is None:
                continue
            # What is encrypted stays hidden, also if it is not the value of a contact field.
            contacts = opened.get(id(row))
            if contacts is None:
                sealed = row["contacts"]
                contacts = opened[id(row)] = json.loads(self._cipher.open(sealed)) if sealed else {}
            if contacts.get(key):
                values[key] = mask(field.type, str(contacts[key]))
                continue
            value = row.get(key) if field.storage == Storage.column else None
            value = row["attributes"].get(key) if value is None else value
            if value is not None:
                values[key] = HIDDEN if is_hidden(key, field.type) else value
        return values

    def _seal(self, snapshot: Snapshot) -> str:
        text = f"{snapshot.made}.{snapshot.name}"
        return f"{base64.urlsafe_b64encode(self._mark(text)).decode()}.{text}"

    def _open(self, cursor: str) -> Snapshot:
        mark, _, text = cursor.partition(".")
        good = base64.urlsafe_b64encode(self._mark(text)).decode()
        if not hmac.compare_digest(mark.encode(), good.encode()):
            raise ApiError(400, "invalid_cursor", "Run the search again.")
        made, _, name = text.partition(".")
        if time.time() - int(made) > CURSOR_SECONDS:
            raise _expired()
        return Snapshot(int(made), name)

    def _mark(self, snapshot: str) -> bytes:
        value = json.dumps([self._ctx.account_id, str(self._entity), snapshot])
        return self._cipher.digest("search_cursor", value)

    async def total(self, body: TotalBody) -> int:
        """The exact number of records."""
        self._check(body.filters)
        index = alias(self._client, self._entity)
        query = {"query": self._query(body.filters, await self._open_markets())}
        return int((await self._client.request("POST", f"/{index}/_count", query))["count"])

    async def counts(self, body: CountsBody) -> dict[str, list[ValueCount]]:
        """The most frequent values of each field, with the number of records."""
        faults = problems(body.filters, self._fields)
        for number, item in enumerate(body.fields):
            field = self._keys.get(item.field)
            if (
                field is None
                or not field.filterable
                or not field.visible
                or is_hidden(field.key, field.type)
                or field.type in (FieldType.date, FieldType.decimal)
            ):
                faults[f"fields.{number}.field"] = "This field has no list of values."
        if faults:
            raise _invalid(faults)
        markets = await self._open_markets()
        parts = self._count_parts(body, markets)
        index = alias(self._client, self._entity)
        answer = await self._client.request(
            "POST", f"/{index}/_search", {"size": 0, "track_total_hits": False, "aggs": parts}
        )
        return {
            name.removeprefix(_COUNT): [
                ValueCount(
                    value=self._label(bucket),
                    count=_rounded(bucket["doc_count"]),
                    exact=bucket["doc_count"] <= RESULT_LIMIT,
                )
                for bucket in found["buckets"]
            ]
            for part in answer["aggregations"].values()
            for name, found in part.items()
            if name.startswith(_COUNT)
        }

    def _count_parts(self, body: CountsBody, markets: list[dict[str, Any]]) -> dict[str, Any]:
        """Fields with the same filter share one part, so a long filter is there only one time."""
        parts: dict[str, Any] = {}
        names: dict[str, str] = {}
        for item in body.fields:
            query = self._query(_without(body.filters, item.field), markets)
            name = names.setdefault(json.dumps(query, sort_keys=True), f"part{len(names)}")
            part = parts.setdefault(name, {"filter": query, "aggs": {}})
            part["aggs"][_COUNT + item.field] = self._count_values(item)
        return parts

    def _count_values(self, item: CountField) -> dict[str, Any]:
        terms: dict[str, Any] = {"field": item.field, "size": COUNT_VALUES}
        values: dict[str, Any] = {"terms": terms}
        kind = self._keys[item.field].type
        if kind not in (FieldType.integer, FieldType.boolean):
            # The index joins "Pune" and "PUNE". The most frequent spelling is the label.
            values["aggs"] = {"label": {"terms": {"field": f"{item.field}.raw", "size": 5}}}
            if item.starts_with:
                terms["include"] = _literal(_folded(item.starts_with)) + ".*"
        return values

    def _label(self, bucket: dict[str, Any]) -> str:
        if "key_as_string" in bucket:
            return str(bucket["key_as_string"])
        key = str(bucket["key"])
        # In a list field, the other values of the record are also in these buckets.
        for label in bucket.get("label", {}).get("buckets", []):
            if _folded(label["key"]) == key:
                return str(label["key"])
        return key

    def _check(self, filters: Group) -> None:
        if faults := problems(filters, self._fields):
            raise _invalid(faults)


def _without(tree: Group, key: str) -> Group:
    """The filters without the selected values of one field.

    So a customer sees how many records a second value adds.
    """
    if tree.any is not None:
        return tree
    return Group(
        all=[
            node
            for node in tree.all or []
            if not (
                isinstance(node, Rule)
                and node.field == key
                and node.op == Op.is_
                and not node.exclude
                and node.match == "any"
            )
        ]
    )
