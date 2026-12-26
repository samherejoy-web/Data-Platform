"""The steps of an import batch. Each step by staff makes one audit row in the same transaction.

The long work is in jobs. A step only changes the status and adds the job.
"""

import json
import math
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, NamedTuple

from anyio import to_thread
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead import audit
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.fields.models import FieldDef, FieldStatus
from prooflead.imports.archives import MIN_FREE
from prooflead.imports.mapping import (
    MapField,
    MapItem,
    fingerprint,
    has_contact_value,
    problems,
    profile,
    suggest,
)
from prooflead.imports.models import (
    PART_BYTES,
    Batch,
    BatchCreate,
    BatchDetail,
    BatchOut,
    ColumnOut,
    FieldOut,
    Status,
)
from prooflead.imports.readers import BadFile, open_tables
from prooflead.jobs import WORKER, enqueue
from prooflead.storage import Storage

PROFILE, DRY_RUN, RUN, UNDO = "import.profile", "import.dry_run", "import.run", "import.undo"
# A suggestion with this score is accepted before the operator looks at it.
SURE = 90
LIST_LIMIT = 100
REJECT_LIMIT = 500
# After these faults of the server, staff can start the same step again.
CAN_CONTINUE = ("internal_error", "no_space")
# The system writes these fields, so a file cannot.
_SYSTEM_KEYS = ("source_class", "source_name", "import_batch", "created_date", "updated_date",
                "data_score")  # fmt: skip
SYSTEM_KEYS = frozenset((*_SYSTEM_KEYS, *(f"company_{key}" for key in _SYSTEM_KEYS)))


def part_key(upload_id: uuid.UUID, number: int) -> str:
    return f"imports/{upload_id}/{number:05}"


def part_count(size_bytes: int) -> int:
    return math.ceil(size_bytes / PART_BYTES)


def _part_size(size_bytes: int, number: int) -> int:
    return min(PART_BYTES, size_bytes - (number - 1) * PART_BYTES)


def _for_audit(mapping: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The mapping without the values of a lookup, because they are content of the file."""
    return [
        item | {"argument": f"{len(item['argument'])} values"}
        if isinstance(item["argument"], dict)
        else item
        for item in mapping
    ]


def _conflict(code: str, message: str) -> ApiError:
    return ApiError(409, code, message)


async def map_fields(session: AsyncSession) -> list[MapField]:
    query = select(FieldDef).where(FieldDef.status == FieldStatus.active)
    order = (FieldDef.entity.desc(), FieldDef.position, FieldDef.key)
    return [
        MapField(
            key=field.key,
            label=field.label,
            entity=field.entity,
            type=field.type,
            synonyms=field.synonyms,
        )
        for field in await session.scalars(query.order_by(*order))
        if field.key not in SYSTEM_KEYS
    ]


class ImportService:
    """One service works in one transaction, for one request."""

    def __init__(
        self, session: AsyncSession, ctx: AccessContext, cipher: ContactCipher | None
    ) -> None:
        self._session = session
        self._ctx = ctx
        self._cipher = cipher

    async def create(self, data: BatchCreate) -> Batch:
        if self._cipher is None:
            raise ApiError(503, "keys_missing", "The server has no keys for contact values.")
        batch_id = uuid.uuid4()
        batch = Batch(id=batch_id, upload_id=batch_id, created_by=self._ctx.user_id)
        for name, value in data.model_dump().items():
            setattr(batch, name, value)
        self._session.add(batch)
        await self._session.flush()
        await self._record("import.create", batch, {"filename": batch.filename})
        return batch

    async def newest(self) -> Sequence[Batch]:
        query = select(Batch).order_by(Batch.created_at.desc(), Batch.id).limit(LIST_LIMIT)
        return (await self._session.scalars(query)).all()

    async def upload_of(self, batch_id: uuid.UUID, number: int, size: int) -> uuid.UUID:
        """Checks one part before the server stores it, and returns the ID of the upload."""
        batch = await self._get(batch_id)
        self._need(batch, Status.uploading)
        if not 1 <= number <= part_count(batch.size_bytes):
            raise ApiError(422, "bad_part", "The file has no part with this number.")
        if size != _part_size(batch.size_bytes, number):
            raise ApiError(422, "bad_part", "This part does not have the correct size.")
        return batch.upload_id

    async def add_part(self, batch_id: uuid.UUID, number: int, size: int) -> None:
        # The upload can end while a slow part arrives, so look at the status again.
        batch = await self._get(batch_id, lock=True)
        self._need(batch, Status.uploading)
        await self._session.execute(
            text(
                "INSERT INTO core.import_parts (upload_id, number, size_bytes)"
                " VALUES (:upload, :number, :size) ON CONFLICT DO NOTHING"
            ),
            {"upload": batch.upload_id, "number": number, "size": size},
        )

    async def complete(self, batch_id: uuid.UUID) -> Batch:
        batch = await self._get(batch_id, lock=True)
        if not (self._stopped(batch) and not batch.columns):
            self._need(batch, Status.uploading)
        found = await self._session.scalar(
            text("SELECT count(*) FROM core.import_parts WHERE upload_id = :upload"),
            {"upload": batch.upload_id},
        )
        if found != part_count(batch.size_bytes):
            raise _conflict("parts_missing", "Some parts of the file did not arrive.")
        await self._step(batch, Status.profiling, PROFILE)
        return batch

    async def detail(self, batch_id: uuid.UUID) -> BatchDetail:
        batch = await self._get(batch_id)
        examples = self._examples(batch)
        fields = await map_fields(self._session) if batch.columns else []
        return BatchDetail(
            **BatchOut.model_validate(batch).model_dump(),
            columns=[
                ColumnOut(**column, examples=examples.get(str(column["position"]), []))
                for column in batch.columns
            ],
            fields=[FieldOut.model_validate(field) for field in fields],
            mapping=self._mapping(batch),
            problems=self._problems(batch, fields),
            dry_run_current=batch.dry_version == batch.mapping_version,
        )

    async def save_mapping(
        self, batch_id: uuid.UUID, version: int, items: Sequence[MapItem]
    ) -> None:
        batch = await self._get(batch_id, version, lock=True)
        self._need(batch, Status.mapping, Status.ready)
        before = {"mapping": _for_audit(batch.mapping)}
        batch.mapping = [item.model_dump(mode="json") for item in items]
        batch.mapping_version += 1
        batch.status = Status.mapping
        batch.version += 1
        await self._session.flush()
        await self._record("import.mapping", batch, {"mapping": _for_audit(batch.mapping)}, before)

    async def dry_run(self, batch_id: uuid.UUID, version: int) -> Batch:
        batch = await self._get(batch_id, version, lock=True)
        self._need(batch, Status.mapping, Status.ready)
        await self._refuse_problems(batch)
        batch.dry_version, batch.dry_counts = batch.mapping_version, None
        await self._step(batch, Status.dry_run, DRY_RUN)
        return batch

    async def start(self, batch_id: uuid.UUID, version: int) -> Batch:
        batch = await self._get(batch_id, version, lock=True)
        # An import that stopped continues at its checkpoint.
        again = self._stopped(batch) and bool(batch.columns)
        if not again:
            self._need(batch, Status.mapping, Status.ready)
        # The list of fields can change after the dry run.
        await self._refuse_problems(batch)
        tested = batch.dry_version == batch.mapping_version
        if not tested or not (again or batch.status == Status.ready):
            raise _conflict("dry_run_needed", "Do a dry run of this mapping first.")
        await self._save_template(batch)
        await self._step(batch, Status.running, RUN)
        return batch

    async def undo(self, batch_id: uuid.UUID, version: int, reason: str) -> Batch:
        batch = await self._get(batch_id, version, lock=True)
        self._need(batch, Status.done, Status.failed)
        await self._step(batch, Status.undoing, UNDO, reason)
        return batch

    async def rejects(self, batch_id: uuid.UUID, after: int) -> list[Any]:
        await self._get(batch_id)
        rows = await self._session.execute(
            text(
                "SELECT row_number, kind, reason FROM core.import_rejects"
                " WHERE batch_id = :batch AND row_number > :after"
                " ORDER BY row_number LIMIT :limit"
            ),
            {"batch": batch_id, "after": after, "limit": REJECT_LIMIT},
        )
        return list(rows)

    async def _get(
        self, batch_id: uuid.UUID, version: int | None = None, lock: bool = False
    ) -> Batch:
        batch = await self._session.get(Batch, batch_id, with_for_update=lock or None)
        if batch is None:
            raise ApiError(404, "not_found", "This import does not exist.")
        if version is not None and batch.version != version:
            raise _conflict("version_conflict", "The import changed. Load it again.")
        return batch

    @staticmethod
    def _stopped(batch: Batch) -> bool:
        return batch.status == Status.failed and batch.error_code in CAN_CONTINUE

    @staticmethod
    def _need(batch: Batch, *statuses: Status) -> None:
        if batch.status not in statuses:
            raise _conflict("wrong_status", "The import is not at this step.")

    @staticmethod
    def _mapping(batch: Batch) -> list[MapItem]:
        return [MapItem.model_validate(item) for item in batch.mapping]

    def _problems(self, batch: Batch, fields: Sequence[MapField]) -> dict[str, str]:
        if not batch.columns:
            return {}
        headers = [column["header"] for column in batch.columns]
        return problems(self._mapping(batch), headers, fields)

    async def _refuse_problems(self, batch: Batch) -> None:
        if found := self._problems(batch, await map_fields(self._session)):
            message = "Correct the mapping first."
            raise ApiError(422, "mapping_problems", message, found)

    def _examples(self, batch: Batch) -> dict[str, list[str]]:
        if batch.examples is None or self._cipher is None:
            return {}
        found: dict[str, list[str]] = json.loads(self._cipher.open(batch.examples))
        return found

    async def _save_template(self, batch: Batch) -> None:
        await self._session.execute(
            text(
                "INSERT INTO core.import_templates (fingerprint, mapping, batch_id)"
                " VALUES (:key, CAST(:mapping AS jsonb), :batch)"
                " ON CONFLICT (fingerprint) DO UPDATE"
                " SET mapping = excluded.mapping, batch_id = excluded.batch_id, updated_at = now()"
            ),
            {
                "key": fingerprint([column["header"] for column in batch.columns]),
                "mapping": json.dumps(batch.mapping),
                "batch": batch.id,
            },
        )

    async def _step(
        self, batch: Batch, status: Status, job: str, reason: str | None = None
    ) -> None:
        before = {"status": batch.status}
        batch.status = status
        batch.error_code = batch.finished_at = None
        batch.version += 1
        await self._session.flush()
        # The version is in the key. So a job that ends now does not hide the new one.
        unique = f"{batch.id}:{batch.version}"
        await enqueue(self._session, job, {"batch": str(batch.id)}, unique=unique)
        await self._record(job, batch, {"status": status}, before, reason)

    async def _record(
        self,
        action: str,
        batch: Batch,
        after: dict[str, Any],
        before: dict[str, Any] | None = None,
        reason: str | None = None,
    ) -> None:
        # The audit lock is global, so this is the last step of each write.
        target = f"import:{batch.id}"
        await audit.record(self._session, self._ctx, action, target, before, after, reason)


# The work of the profile job


@asynccontextmanager
async def local_copy(
    storage: Storage, upload_id: uuid.UUID, size_bytes: int
) -> AsyncIterator[Path]:
    """The uploaded file on the disk of the worker. The file goes away at the end."""
    with tempfile.TemporaryDirectory(prefix="import-") as folder:
        if shutil.disk_usage(folder).free < size_bytes + MIN_FREE:
            raise BadFile("no_space")
        path = Path(folder) / "upload"
        with path.open("wb") as file:
            for number in range(1, part_count(size_bytes) + 1):
                data = await storage.get(part_key(upload_id, number))
                if data is None:
                    raise BadFile("parts_missing")
                await to_thread.run_sync(file.write, data)
        yield path


class _Profiled(NamedTuple):
    name: str
    columns: list[dict[str, Any]]
    examples: dict[str, list[str]]
    headers: list[str]


def _profile_file(path: Path, filename: str, fields: Sequence[MapField]) -> list[_Profiled]:
    found = []
    for table in open_tables(path, filename):
        if has_contact_value(table.headers):
            raise BadFile("no_header")
        columns = profile(table)
        guesses = {guess.position: guess for guess in suggest(columns, fields)}
        found.append(
            _Profiled(
                table.name,
                [
                    {
                        "position": column.position,
                        "header": column.header,
                        "fill_rate": column.fill_rate,
                        "distinct": column.distinct,
                        "suggested": guesses[column.position].key,
                        "score": guesses[column.position].score,
                        "choices": guesses[column.position].choices,
                    }
                    for column in columns
                ],
                {str(column.position): column.examples for column in columns},
                table.headers,
            )
        )
    return found


def _first_mapping(columns: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for column in columns:
        sure = column["suggested"] is not None and column["score"] >= SURE
        item = MapItem(
            position=column["position"],
            action="map" if sure else "undecided",
            key=column["suggested"] if sure else None,
        )
        items.append(item.model_dump(mode="json"))
    return items


async def fail(database: Database, batch_id: uuid.UUID, code: str, during: Status) -> None:
    """Ends the step that failed. If the batch is at a different step now, nothing changes."""
    status = Status.failed
    if during == Status.dry_run and code in CAN_CONTINUE:
        # A dry run changed nothing, so staff can do it again.
        status = Status.mapping
    if during == Status.undoing:
        # Some values are gone, so only the undo can run again.
        code = "undo_failed"
    async with database.session(WORKER) as session:
        await session.execute(
            text(
                "UPDATE core.import_batches SET status = :status, error_code = :code,"
                " version = version + 1, finished_at = now() WHERE id = :id AND status = :during"
            ),
            {"id": batch_id, "code": code, "status": status, "during": during},
        )


async def profile_upload(
    database: Database, storage: Storage, cipher: ContactCipher, batch_id: uuid.UUID
) -> None:
    """Reads the start of each table and suggests a field for each column. It can run again."""
    async with database.session(WORKER) as session:
        batch = await session.get(Batch, batch_id)
        fields = await map_fields(session)
    if batch is None or batch.status != Status.profiling:
        return
    try:
        async with local_copy(storage, batch.upload_id, batch.size_bytes) as path:
            tables = await to_thread.run_sync(_profile_file, path, batch.filename, fields)
    except BadFile as error:
        await fail(database, batch_id, error.code, Status.profiling)
        return
    async with database.session(WORKER) as session:
        first = await session.get(Batch, batch_id, with_for_update=True)
        if first is None or first.status != Status.profiling:
            return
        for number, table in enumerate(tables):
            # Each table after the first one gets its own batch.
            row = first if number == 0 else Batch(id=uuid.uuid4(), created_by=first.created_by)
            if number:
                for name in ("upload_id", "filename", "size_bytes", "source_name", "source_class",
                             "source_date", "priority"):  # fmt: skip
                    setattr(row, name, getattr(first, name))
                session.add(row)
            saved = await session.scalar(
                text("SELECT mapping FROM core.import_templates WHERE fingerprint = :key"),
                {"key": fingerprint(table.headers)},
            )
            row.table_name = table.name
            row.columns = table.columns
            row.examples = cipher.seal(json.dumps(table.examples))
            row.mapping = saved or _first_mapping(table.columns)
            row.mapping_version = 1
            row.status = Status.mapping
            row.version = 1 if number else first.version + 1


async def count_open(session: AsyncSession) -> int:
    """The number of batches that wait for staff or run."""
    ended = (Status.done, Status.failed, Status.undone)
    return await session.scalar(select(func.count(Batch.id)).where(Batch.status.not_in(ended))) or 0
