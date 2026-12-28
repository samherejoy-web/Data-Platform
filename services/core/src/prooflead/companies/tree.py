"""The company tree: which company belongs to which company.

A decision of the staff wins. If there is none, the parent domain of the files decides. A name
alone is a weak match, so it only makes a line in the review list. `link_parents` compares all
links with these sources. It runs after each import and each undo, so a parent can also come in a
later file. The tables `companies` and `company_closure` have only the result.
"""

import json
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.control.entries import queue_records
from prooflead.db import AccessContext
from prooflead.errors import ApiError
from prooflead.fields.models import Entity

MAX_DEPTH = 10
# Any fixed number. All loads, undos and changes of the tree take the same lock, so two batches
# cannot make the same record two times. A load cleans its rows without it. A dry run
# keeps it.
LOCK = text("SELECT pg_advisory_xact_lock(7266003)")


class Relation(StrEnum):
    subsidiary = "subsidiary"
    branch = "branch"
    brand = "brand"
    gcc_unit = "gcc_unit"


@dataclass(frozen=True)
class Link:
    parent: uuid.UUID
    relation: str
    source: str
    confidence: int


# One query for all sources needs minutes and more than 700 MB for its plan, because row security
# hides the types of the joins of 64 partitions from the planner. So each source has a small query.
_DECISIONS = text("""
    SELECT DISTINCT ON (company_id) company_id, decided, parent_id, relation
    FROM core.company_moves WHERE CAST(:one AS uuid) IS NULL OR company_id = :one
    ORDER BY company_id, id DESC
""")
_ACTIVE = text("""
    SELECT id, status = 'active' AS active, merged_into FROM core.companies
    WHERE id = ANY(CAST(:ids AS uuid[]))
""")
# Two companies with the same domain give no link, because we do not know which one is correct.
_FILES = """
    SELECT c.id, p.id AS parent_id, CASE
             WHEN c.attributes ->> 'company_relation_type' IN
                  ('subsidiary', 'branch', 'brand', 'gcc_unit')
             THEN c.attributes ->> 'company_relation_type'
             WHEN c.attributes ? 'gcc_unit' THEN 'gcc_unit' ELSE 'subsidiary' END AS relation
    FROM core.companies c JOIN LATERAL (
        SELECT min(p.id::text)::uuid AS id FROM core.companies p
        WHERE p.domain = c.parent_domain AND p.status = 'active' AND p.id <> c.id
        HAVING count(*) = 1
    ) p ON true
    WHERE c.status = 'active' AND c.parent_domain IS NOT NULL
      AND c.parent_domain IS DISTINCT FROM c.domain
"""
_NOW = """
    SELECT id, parent_id, relation_type, relation_source FROM core.companies
    WHERE parent_id IS NOT NULL
"""
_WRITE_LINKS = text("""
    UPDATE core.companies c SET parent_id = n.parent_id, relation_type = n.relation,
        relation_source = n.source, relation_confidence = n.confidence,
        relation_valid_from = CASE WHEN n.parent_id IS NOT NULL THEN CURRENT_DATE END
    FROM jsonb_to_recordset(CAST(:rows AS jsonb))
        AS n(id uuid, parent_id uuid, relation text, source text, confidence integer)
    WHERE c.id = n.id
""")
_WRITE_TOPS = text("""
    UPDATE core.companies c SET ultimate_parent_id = n.top
    FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS n(id uuid, top uuid)
    WHERE c.id = n.id AND c.ultimate_parent_id IS DISTINCT FROM n.top
""")
# With "= ANY", the plan has a copy of all IDs for each partition. For 50,000 companies that needs
# more than 700 MB.
_CLEAR_CLOSURE = text("""
    DELETE FROM core.company_closure
    WHERE descendant_id IN (SELECT unnest(CAST(:ids AS uuid[])))
""")
_WRITE_CLOSURE = text("""
    INSERT INTO core.company_closure (ancestor_id, descendant_id, depth)
    SELECT above, below, depth FROM jsonb_to_recordset(CAST(:rows AS jsonb))
        AS n(above uuid, below uuid, depth integer)
""")


class Forest:
    """The links in memory. `add` refuses a link that makes a cycle or too many levels."""

    def __init__(self, parents: Mapping[uuid.UUID, uuid.UUID]) -> None:
        self.parent = dict(parents)
        self.children: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        for child, parent in parents.items():
            self.children[parent].add(child)

    def above(self, company: uuid.UUID) -> list[uuid.UUID]:
        """The companies above, from the nearest to the top."""
        found: list[uuid.UUID] = []
        while company in self.parent and len(found) <= MAX_DEPTH:
            company = self.parent[company]
            found.append(company)
        return found

    def levels(self, company: uuid.UUID) -> list[list[uuid.UUID]]:
        """The company, then the companies on each level below it."""
        found = [[company]]
        while below := [c for one in found[-1] for c in sorted(self.children.get(one, ()))]:
            found.append(below)
        return found

    def remove(self, company: uuid.UUID) -> None:
        parent = self.parent.pop(company, None)
        if parent is not None:
            self.children[parent].discard(company)

    def add(self, company: uuid.UUID, parent: uuid.UUID) -> bool:
        chain = [parent, *self.above(parent)]
        # The company has no parent here, so the chain can only meet it at its end.
        if company in chain or len(chain) + len(self.levels(company)) - 1 > MAX_DEPTH:
            return False
        self.parent[company] = parent
        self.children[parent].add(company)
        return True


async def _links(session: AsyncSession) -> dict[uuid.UUID, uuid.UUID]:
    rows = await session.execute(
        text("SELECT id, parent_id FROM core.companies WHERE parent_id IS NOT NULL")
    )
    return {row.id: row.parent_id for row in rows}


async def _apply(
    session: AsyncSession, changes: Mapping[uuid.UUID, Link | None]
) -> list[uuid.UUID]:
    """Writes the links. The result has the companies whose new link is not possible.

    Such a company has no parent after this.
    """
    old = await _links(session)
    forest = Forest(old)
    for company in changes:
        forest.remove(company)
    refused = [
        company
        for company, link in changes.items()
        if link is not None and not forest.add(company, link.parent)
    ]
    rows: list[dict[str, Any]] = []
    for company, link in changes.items():
        used = None if company in refused else link
        if used is None and company not in old:
            continue
        rows.append(
            {
                "id": str(company),
                "parent_id": used and str(used.parent),
                "relation": used and used.relation,
                "source": used and used.source,
                "confidence": used and used.confidence,
            }
        )
    if not rows:
        return refused
    await session.execute(_WRITE_LINKS, {"rows": json.dumps(rows)})
    moved: set[uuid.UUID] = set()
    for row in rows:
        company = uuid.UUID(row["id"])
        if company not in moved:
            moved |= {one for level in forest.levels(company) for one in level}
    chains = {company: forest.above(company) for company in moved}
    await session.execute(_CLEAR_CLOSURE, {"ids": list(moved)})
    closure = [
        {"above": str(top), "below": str(company), "depth": depth}
        for company, chain in chains.items()
        for depth, top in enumerate(chain, start=1)
    ]
    tops = [
        {"id": str(company), "top": str(chain[-1]) if chain else None}
        for company, chain in chains.items()
    ]
    await session.execute(_WRITE_CLOSURE, {"rows": json.dumps(closure)})
    await session.execute(_WRITE_TOPS, {"rows": json.dumps(tops)})
    # The people of these companies follow, because the search filters them by the tree.
    await queue_records(session, Entity.company, moved)
    return refused


async def _wanted(session: AsyncSession, one: uuid.UUID | None) -> dict[uuid.UUID, Link]:
    """The links that the decisions and the files give, for all companies or for one."""
    decisions = {
        row.company_id: row
        for row in await session.execute(_DECISIONS, {"one": one})
        if row.decided
    }
    only = "" if one is None else " AND c.id = :one"
    values = {} if one is None else {"one": one}
    wanted = {
        row.id: Link(row.parent_id, row.relation, "import", 80)
        for row in await session.execute(text(_FILES + only), values)
        if row.id not in decisions
    }
    moved = {key: row for key, row in decisions.items() if row.parent_id is not None}
    known = await _states(session, {*moved, *(row.parent_id for row in moved.values())})
    # The parent of a decision can be a part of a different company now.
    known |= await _states(session, {row.merged_into for row in known.values() if row.merged_into})
    for company, row in moved.items():
        target = known.get(row.parent_id)
        parent = (target.merged_into if target else None) or row.parent_id
        states = [known.get(company), known.get(parent)]
        if parent != company and all(state is not None and state.active for state in states):
            wanted[company] = Link(parent, row.relation, "staff", 100)
    return wanted


async def _states(session: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Any]:
    if not (wanted := list(ids)):
        return {}
    return {row.id: row for row in await session.execute(_ACTIVE, {"ids": wanted})}


async def _changes(
    session: AsyncSession, one: uuid.UUID | None = None
) -> dict[uuid.UUID, Link | None]:
    """The companies whose link of now is not the wanted link."""
    only = "" if one is None else " AND id = :one"
    values = {} if one is None else {"one": one}
    now = {
        row.id: (row.parent_id, row.relation_type, row.relation_source)
        for row in await session.execute(text(_NOW + only), values)
    }
    wanted = await _wanted(session, one)
    changes: dict[uuid.UUID, Link | None] = {
        company: link
        for company, link in wanted.items()
        if now.get(company) != (link.parent, link.relation, link.source)
    }
    changes |= {company: None for company in now if company not in wanted}
    return dict(sorted(changes.items()))


async def link_parents(session: AsyncSession) -> int:
    """Corrects all links from their sources. The result is the number of changes.

    A link that is not possible stays in the review list, so the next call finds it again.
    """
    await session.execute(LOCK)
    changes = await _changes(session)
    refused = await _apply(session, changes)
    return len(changes) - len(refused)


async def _company(session: AsyncSession, company: uuid.UUID) -> Any:
    row = (
        await session.execute(
            text(
                "SELECT id, parent_id, relation_type, relation_source FROM core.companies"
                " WHERE id = :id AND status = 'active'"
            ),
            {"id": company},
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "company_not_found", "There is no company with this ID.")
    return row


async def _decide(
    session: AsyncSession,
    ctx: AccessContext,
    action: str,
    company: uuid.UUID,
    decision: Mapping[str, Any],
    reason: str,
) -> None:
    before = await _company(session, company)
    await session.execute(
        text(
            "INSERT INTO core.company_moves"
            " (company_id, decided, parent_id, relation, reason, created_by)"
            " VALUES (:company, :decided, :parent, :relation, :reason, :by)"
        ),
        {**decision, "company": company, "reason": reason, "by": ctx.user_id},
    )
    if await _apply(session, await _changes(session, company)):
        # The error rolls the decision back too.
        raise ApiError(
            409,
            "tree_not_possible",
            "The parent is below this company, or the tree has more than 10 levels.",
        )
    after = await _company(session, company)

    def state(row: Any) -> dict[str, Any]:
        return {
            "parent": row.parent_id and str(row.parent_id),
            "relation": row.relation_type,
            "source": row.relation_source,
        }

    await record(session, ctx, action, f"company:{company}", state(before), state(after), reason)


async def set_parent(
    session: AsyncSession,
    ctx: AccessContext,
    company: uuid.UUID,
    parent: uuid.UUID | None,
    relation: Relation | None,
    reason: str,
) -> None:
    """The decision of a staff member. No later file changes it."""
    await session.execute(LOCK)
    if parent == company:
        raise ApiError(409, "tree_not_possible", "A company cannot be its own parent.")
    if parent is not None:
        await _company(session, parent)
    decision = {
        "decided": True,
        "parent": parent,
        "relation": None if parent is None else str(relation or Relation.subsidiary),
    }
    await _decide(session, ctx, "company.move", company, decision, reason)


async def undo_move(
    session: AsyncSession, ctx: AccessContext, company: uuid.UUID, reason: str
) -> None:
    """Goes back to the decision before the last one, or to the files."""
    await session.execute(LOCK)
    rows = (
        await session.execute(
            text(
                "SELECT decided, parent_id AS parent, relation FROM core.company_moves"
                " WHERE company_id = :id ORDER BY id DESC LIMIT 2"
            ),
            {"id": company},
        )
    ).all()
    if not rows:
        raise ApiError(409, "nothing_to_undo", "No person moved this company.")
    before = rows[1]._asdict() if len(rows) == 2 else None
    files = {"decided": False, "parent": None, "relation": None}
    await _decide(session, ctx, "company.move_undo", company, before or files, reason)


_REVIEW = text("""
    SELECT c.id, c.company_name AS name, c.parent_company, c.parent_domain,
           p.id AS candidate_id, p.company_name AS candidate, p.domain AS candidate_domain
    FROM core.companies c JOIN LATERAL (
        SELECT p.id, p.company_name, p.domain FROM core.companies p
        WHERE p.status = 'active' AND p.id <> c.id AND p.domain = c.parent_domain
        UNION
        SELECT p.id, p.company_name, p.domain FROM core.companies p
        WHERE p.status = 'active' AND p.id <> c.id
          AND lower(p.company_name) = lower(c.parent_company)
        ORDER BY id LIMIT 5
    ) p ON true
    WHERE c.status = 'active' AND c.parent_id IS NULL AND c.id > :after
      AND (c.parent_company IS NOT NULL OR c.parent_domain IS NOT NULL)
      AND NOT coalesce((SELECT m.decided FROM core.company_moves m
                        WHERE m.company_id = c.id ORDER BY m.id DESC LIMIT 1), false)
    ORDER BY c.id, p.id LIMIT :limit
""")


async def reviews(session: AsyncSession, after: uuid.UUID, limit: int) -> list[dict[str, Any]]:
    """Companies without a parent, with the possible parents. A person decides."""
    rows = await session.execute(_REVIEW, {"after": after, "limit": limit})
    return [dict(row) for row in rows.mappings()]


async def forget(session: AsyncSession, companies: Iterable[uuid.UUID]) -> None:
    """Removes deleted companies from the tree. `link_parents` then corrects the others."""
    await session.execute(
        text(
            "DELETE FROM core.company_closure WHERE descendant_id = ANY(CAST(:ids AS uuid[]))"
            " OR ancestor_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": list(companies)},
    )
