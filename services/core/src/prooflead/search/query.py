"""Changes a filter tree into an OpenSearch query.

A value of a customer is only a value here. No part of the query language comes from it.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from prooflead.fields.models import FieldDef, FieldType, is_hidden
from prooflead.search.filters import (
    ANYWHERE,
    ANYWHERE_FIELDS,
    CENTRE,
    COMPANY,
    TREE,
    Group,
    Op,
    Rule,
)

Query = dict[str, Any]
_TEXT = (FieldType.text, FieldType.keyword, FieldType.keyword_list, FieldType.url)
# The place of a word search, for example "anywhere:title". The result shows which field matched.
MATCHED = f"{ANYWHERE}:"


def _any(queries: Sequence[Query]) -> Query:
    if len(queries) == 1:
        return queries[0]
    return {"bool": {"should": list(queries), "minimum_should_match": 1}}


def _all(queries: Sequence[Query]) -> Query:
    return queries[0] if len(queries) == 1 else {"bool": {"filter": list(queries)}}


def _words(name: str, op: str, value: str) -> Query:
    if op == Op.phrase:
        return {"match_phrase": {f"{name}.words": {"query": value}}}
    return {"match": {f"{name}.words": {"query": value, "operator": "and"}}}


def _anywhere(rule: Rule, fields: Mapping[str, FieldDef]) -> Query:
    # An archived field is not in the search.
    places = [
        name
        for name in ANYWHERE_FIELDS
        if name in fields and fields[name].filterable and fields[name].type in _TEXT
    ]
    if not places:
        return {"match_none": {}}

    def one(value: str) -> Query:
        found = []
        for name in places:
            named = _words(name, rule.op, value)
            next(iter(named.values()))[f"{name}.words"]["_name"] = MATCHED + name
            found.append(named)
        return _any(found)

    return (_all if rule.match == "all" else _any)([one(value) for value in rule.values])


def _rule(rule: Rule, fields: Mapping[str, FieldDef]) -> Query:
    if rule.field == TREE:
        return {"terms": {TREE: [value.lower() for value in rule.values]}}
    if rule.field == COMPANY:
        return {"terms": {"company_id": [value.lower() for value in rule.values]}}
    if rule.field == CENTRE:
        return {"terms": {CENTRE: list(rule.values)}}
    if rule.field == ANYWHERE:
        return _anywhere(rule, fields)
    kind, name, values = fields[rule.field].type, rule.field, rule.values
    if rule.op == Op.known:
        return {"term": {"known": name}}
    if rule.op == Op.unknown:
        return {"bool": {"must_not": [{"term": {"known": name}}]}}
    if is_hidden(name, kind):
        raise ValueError("a contact field has no value in the index")
    if rule.op == Op.between:
        low, high = values
        limits = {"gte": low, "lte": high}
        return {"range": {name: {side: value for side, value in limits.items() if value}}}
    if rule.op == Op.before:
        return {"range": {name: {"lt": values[0]}}}
    if rule.op == Op.after:
        return {"range": {name: {"gt": values[0]}}}
    if rule.op == Op.is_:
        if rule.match == "all":
            return _all([{"term": {name: {"value": value}}} for value in values])
        return {"terms": {name: values}}
    if rule.op == Op.starts_with:
        parts: list[Query] = [{"prefix": {name: {"value": value}}} for value in values]
    else:
        parts = [_words(name, rule.op, value) for value in values]
    return (_all if rule.match == "all" else _any)(parts)


def to_query(tree: Group, fields: Sequence[FieldDef]) -> Query:
    """The query for a tree that `problems` accepts."""
    return _group(tree, {field.key: field for field in fields})


def _group(tree: Group, fields: Mapping[str, FieldDef]) -> Query:
    parts = []
    for node in tree.all or tree.any or []:
        if isinstance(node, Group):
            parts.append(_group(node, fields))
            continue
        query = _rule(node, fields)
        parts.append({"bool": {"must_not": [query]}} if node.exclude else query)
    if not parts:
        return {"match_all": {}}
    # A filter gives no score, so OpenSearch can keep its result.
    return {"bool": {"filter": parts}} if tree.any is None else _any(parts)
