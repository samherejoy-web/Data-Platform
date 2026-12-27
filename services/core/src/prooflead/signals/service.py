"""Saves signals, and gives their values to the company records."""

import logging
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.companies.tree import LOCK
from prooflead.db import Database
from prooflead.imports.normalise import own_domain
from prooflead.jobs import WORKER, enqueue
from prooflead.signals.adapters import SignalSource
from prooflead.signals.models import Signal, SignalKind

log = logging.getLogger("prooflead.signals")

READ = "signals"
FIRST_DAYS = 90
_CHUNK = 200
Rebuild = Callable[[AsyncSession, set[uuid.UUID]], Awaitable[None]]
# A provider can report a fact some days late.
_LATE = timedelta(days=7)
_DATES = {
    SignalKind.leadership_change: "leadership_change_date",
    SignalKind.expansion: "expansion_date",
    SignalKind.new_location: "expansion_date",
    SignalKind.acquisition: "acquisition_date",
    SignalKind.layoff: "layoff_date",
}
_LISTS = {
    "titles": "job_titles_in_demand",
    "locations": "job_locations",
    "departments": "hiring_departments",
}

_COMPANIES = text(
    "SELECT domain, min(id::text)::uuid AS id FROM core.companies"
    " WHERE status = 'active' AND domain = ANY(:domains) GROUP BY domain HAVING count(*) = 1"
)
_SAVE = text(
    "INSERT INTO core.company_signals (company_id, kind, happened_on, source, detail)"
    " VALUES (:company, :kind, :on, :source, CAST(:detail AS jsonb))"
    " ON CONFLICT (company_id, kind, happened_on, source) DO UPDATE SET detail = excluded.detail"
    " WHERE company_signals.removed_at IS NULL"
    " AND company_signals.detail IS DISTINCT FROM excluded.detail RETURNING company_id"
)


async def values_of(
    session: AsyncSession, groups: Mapping[uuid.UUID, Collection[uuid.UUID]]
) -> dict[uuid.UUID, dict[str, Any]]:
    """The signal fields of each company. A group has the merged parts of one company."""
    owner = {member: root for root, members in groups.items() for member in members}
    rows = await session.execute(
        text(
            "SELECT company_id, kind, happened_on, detail FROM core.company_signals"
            " WHERE company_id = ANY(CAST(:ids AS uuid[])) AND removed_at IS NULL"
            " ORDER BY happened_on DESC, id DESC"
        ),
        {"ids": list(owner)},
    )
    found: dict[uuid.UUID, dict[str, Any]] = defaultdict(dict)
    for row in rows:
        values, day = found[owner[row.company_id]], row.happened_on.isoformat()
        # The rows start with the newest, so the first value of each field stays.
        values.setdefault("latest_signal_date", day)
        kinds = values.setdefault("signal_types", [])
        if row.kind not in kinds:
            kinds.append(row.kind)
            if row.kind == SignalKind.hiring:
                if row.detail.get("open_jobs") is not None:
                    values["open_jobs"] = row.detail["open_jobs"]
                values |= {
                    field: row.detail[name]
                    for name, field in _LISTS.items()
                    if row.detail.get(name)
                }
        if field := _DATES.get(row.kind):
            values.setdefault(field, day)
    return found


def join(record: dict[str, Any], signals: Mapping[str, Any]) -> None:
    """Adds the signal fields to the values of the files. The newer date wins."""
    newer = signals.get("latest_signal_date", "") >= str(record.get("latest_signal_date") or "")
    for name, value in signals.items():
        old = record.get(name)
        if name == "signal_types" and isinstance(old, list):
            record[name] = list(dict.fromkeys([*value, *old]))
        elif name.endswith("_date"):
            record[name] = max(value, str(old or ""))
        elif old is None or newer:
            record[name] = value


async def save(session: AsyncSession, source: str, signals: Sequence[Signal]) -> set[uuid.UUID]:
    """Saves the signals of known companies. The result has the companies that changed."""
    # The import takes this lock first too, so the two never wait for each other.
    await session.execute(LOCK)
    domains = {signal.company: own_domain(signal.company) for signal in signals}
    rows = await session.execute(_COMPANIES, {"domains": [d for d in domains.values() if d]})
    known = {row.domain: row.id for row in rows}
    today = datetime.now(UTC).date()
    changed: set[uuid.UUID] = set()
    for signal in signals:
        company = known.get(domains[signal.company])
        # A date after today is an error of the provider, and it would stay the newest for ever.
        if company is None or signal.on > today:
            continue
        saved = await session.scalar(
            _SAVE,
            {
                "company": company,
                "kind": str(signal.kind),
                "on": signal.on,
                "source": source,
                "detail": signal.detail.model_dump_json(exclude_defaults=True),
            },
        )
        if saved is not None:
            changed.add(company)
    return changed


async def forget(session: AsyncSession, companies: Iterable[uuid.UUID]) -> None:
    await session.execute(
        text("DELETE FROM core.company_signals WHERE company_id = ANY(CAST(:ids AS uuid[]))"),
        {"ids": list(companies)},
    )


async def _take(session: AsyncSession, key: str, today: date) -> Any:
    """The source with its budget for today. None if a person stopped it."""
    row = (
        await session.execute(
            text(
                "UPDATE core.signal_sources SET used = CASE WHEN used_on = :today THEN used"
                " ELSE 0 END, used_on = :today WHERE key = :key AND enabled"
                " RETURNING daily_budget - used AS left, read_until"
            ),
            {"key": key, "today": today},
        )
    ).one_or_none()
    return row


async def read_source(database: Database, rebuild: Rebuild, key: str, source: SignalSource) -> int:
    """Reads the new signals of one source, up to its budget. The result is the number read.

    `rebuild` makes company records again. A person can stop the source during the read.
    """
    today = datetime.now(UTC).date()
    async with database.session(WORKER) as session:
        state = await _take(session, key, today)
    if state is None or state.left <= 0:
        return 0
    since = today - timedelta(days=FIRST_DAYS)
    if state.read_until is not None:
        since = state.read_until - _LATE
    left, count, complete, fault = state.left, 0, False, None
    signals = source.fetch(since)
    try:
        while left > 0 and not complete:
            part: list[Signal] = []
            try:
                while len(part) < min(_CHUNK, left):
                    part.append(await anext(signals))
            except StopAsyncIteration:
                complete = True
            except Exception as error:
                # The text of a provider can have its key, so only the type goes to the log.
                fault = type(error).__name__
                log.error("signal source failed", extra={"source": key, "error": fault})
            left -= len(part)
            async with database.session(WORKER) as session:
                going = await session.scalar(
                    text(
                        "UPDATE core.signal_sources SET used = used + :count, last_run_at = now(),"
                        " last_fault = :fault WHERE key = :key AND enabled RETURNING true"
                    ),
                    {"key": key, "count": len(part), "fault": fault},
                )
                if not going:
                    return count
                if changed := await save(session, key, part):
                    await rebuild(session, changed)
                next_day = today if complete else None
                if part and not complete and not fault and left <= 0:
                    # The budget is empty. The next read starts at the last day of this one. If all
                    # signals have one day, it starts a day later, because it must not stay there.
                    next_day = max(part[-1].on, since + timedelta(days=1)) + _LATE
                if next_day is not None:
                    await session.execute(
                        text("UPDATE core.signal_sources SET read_until = :day WHERE key = :key"),
                        {"key": key, "day": next_day},
                    )
            count += len(part)
            if fault:
                break
    finally:
        close = getattr(signals, "aclose", None)
        if close is not None:
            await close()
    return count


async def queue_reads(database: Database, sources: Iterable[str]) -> None:
    """Queues one read of each active source, if there was none in the last 23 hours."""
    async with database.session(WORKER) as session:
        for key in sources:
            await session.execute(
                text("INSERT INTO core.signal_sources (key) VALUES (:key) ON CONFLICT DO NOTHING"),
                {"key": key},
            )
            wanted = await session.scalar(
                text(
                    "SELECT enabled AND NOT EXISTS (SELECT FROM core.jobs WHERE kind = :kind"
                    " AND payload ->> 'source' = :key AND created_at > now() - interval '23 hours')"
                    " FROM core.signal_sources WHERE key = :key"
                ),
                {"key": key, "kind": READ},
            )
            if wanted:
                await enqueue(session, READ, {"source": key}, unique=f"source:{key}")
