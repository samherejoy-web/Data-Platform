"""The form of an index, and the document of a record.

A document has the fields that a customer can filter or sort. It never has an email address or a
phone number. `known` has the key of each field with a value, also of the contact fields.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from prooflead.fields.models import Entity, FieldDef, FieldType, Storage, is_hidden
from prooflead.search.filters import CENTRE

# Increase this number after a change of this file. The worker then makes new indexes.
FORMAT = 5
ALIASES = {Entity.person: "people", Entity.company: "companies"}

HIDDEN_FOR = "hidden_for"
# The countries of a person, and their number. All of them must be open.
MARKET = "market_codes"
MARKET_SIZE = "market_size"

# A longer value is not in the index as one term. The text form still finds its words.
_TERM = 1000
_WORDS: dict[str, Any] = {"type": "text", "analyzer": "words", "index_options": "positions"}
_KEYWORD: dict[str, Any] = {
    "type": "keyword",
    "normalizer": "folded",
    "ignore_above": _TERM,
    "fields": {
        # The spelling of the source, for the lists of values.
        "raw": {"type": "keyword", "ignore_above": _TERM},
        "words": _WORDS,
    },
}
_TYPES: dict[str, dict[str, Any]] = {
    FieldType.text: _KEYWORD,
    FieldType.keyword: _KEYWORD,
    FieldType.keyword_list: _KEYWORD,
    FieldType.url: _KEYWORD,
    FieldType.integer: {"type": "long"},
    FieldType.decimal: {"type": "double"},
    FieldType.boolean: {"type": "boolean"},
    FieldType.date: {"type": "date", "format": "strict_date"},
}


def indexed(fields: Iterable[FieldDef], entity: Entity) -> list[FieldDef]:
    """The fields of a document. A person also has the fields of the company."""
    return [
        field
        for field in fields
        if not is_hidden(field.key, field.type)
        and (field.filterable or field.sortable)
        and (field.entity == entity or entity == Entity.person)
    ]


def properties(fields: Iterable[FieldDef]) -> dict[str, Any]:
    return {field.key: _TYPES[field.type] for field in fields}


def index_body(
    fields: Sequence[FieldDef], entity: Entity, *, shards: int = 1, replicas: int = 0
) -> dict[str, Any]:
    used = indexed(fields, entity)
    return {
        "settings": {
            "number_of_shards": shards,
            "number_of_replicas": replicas,
            "refresh_interval": "2s",
            "mapping.total_fields.limit": 2500,
            # One incorrect value must not keep a record out of the index.
            "mapping.ignore_malformed": True,
            "analysis": {
                "normalizer": {
                    "folded": {"type": "custom", "filter": ["lowercase", "asciifolding"]}
                },
                "analyzer": {
                    "words": {
                        "type": "custom",
                        "tokenizer": "standard",
                        "filter": ["lowercase", "asciifolding"],
                    }
                },
            },
        },
        "mappings": {
            "dynamic": False,
            "_meta": {"format": FORMAT, "fields": sorted(field.key for field in used)},
            "properties": {
                "id": {"type": "keyword"},
                "company_id": {"type": "keyword"},
                "known": {"type": "keyword"},
                # The company and all companies above it.
                "company_tree": {"type": "keyword"},
                CENTRE: {"type": "keyword"},
                # The accounts whose own suppression list names the record.
                HIDDEN_FOR: {"type": "keyword"},
                MARKET: {"type": "keyword"},
                MARKET_SIZE: {"type": "integer"},
                **properties(used),
            },
        },
    }


def _value(field: FieldDef, row: Mapping[str, Any]) -> Any:
    value = row.get(field.key) if field.storage == Storage.column else None
    if value is None:
        # A field can have the storage "column" and still have its values in the attributes.
        value = (row.get("attributes") or {}).get(field.key)
    if value is None or value == "" or value == []:
        return None
    if field.type == FieldType.boolean:
        return value if isinstance(value, bool) else None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def document(
    fields: Sequence[FieldDef],
    record: Mapping[str, Any],
    company: Mapping[str, Any] | None,
    contacts: Collection[str],
    tree: Sequence[str],
    hidden_for: Sequence[str] = (),
    market: Sequence[str] = (),
    centre: str | None = None,
) -> dict[str, Any]:
    """`fields` are the active fields. `contacts` has the keys of the contact fields with a value.

    For a company, `record` and `company` are the same row, and it has no `market`.
    """
    result: dict[str, Any] = {"id": str(record["id"]), "company_tree": list(tree)}
    if centre:
        result[CENTRE] = centre
    if hidden_for:
        result[HIDDEN_FOR] = list(hidden_for)
    if market:
        result |= {MARKET: list(market), MARKET_SIZE: len(market)}
    if company is not None:
        result["company_id"] = str(company["id"])
    known = set(contacts)
    for field in fields:
        row = company if field.entity == Entity.company else record
        value = None if row is None else _value(field, row)
        if value is None:
            continue
        known.add(field.key)
        if (field.filterable or field.sortable) and not is_hidden(field.key, field.type):
            result[field.key] = value
    # A contact field of the archive also stays, because its return from there changes no record.
    # No customer can ask for it before that.
    result["known"] = sorted(known)
    return result
