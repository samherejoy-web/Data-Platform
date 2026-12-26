# Release 2 (Data) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An operator loads a CSV, Excel, Access or SQL Server source, confirms a one-to-one mapping, sees a dry run, imports the records without duplicates, and can undo the import.

**Architecture:** Staff upload a file in parts to object storage. A worker process reads jobs from a PostgreSQL table, streams the file, cleans each row, and merges it into `core.people` and `core.companies`. Each written value keeps its batch, so an undo can remove it.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy 2, asyncpg, python-calamine, polars, phonenumbers, charset-normalizer; Java 21, Jackcess, Microsoft JDBC driver; Next.js, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-24-prooflead-design.md`, sections 4, 5.2, 9.2, 10. Edge cases S-E01 to S-E20 are in `mvp1.txt`, section 6.3.

## Global Constraints

- All constraints of `2026-12-24-release-1-base.md` stay. The most important ones are below.
- Licences for new dependencies: MIT, BSD, Apache-2.0, ISC, MPL-2.0 or PostgreSQL only.
- Text that a customer can see never says "verified", "verify" or "verification" about contact data.
- Logs, errors, job rows and audit rows never contain contact values, names or file content. They can contain column positions, counts and reason codes.
- Test data uses `.example` domains and 555 phone numbers. For India, use numbers that a test makes, and never a number from a real file.
- One source column goes to one field. One field takes its value from one source column. Only a split or a join that the operator selects can differ.
- Counts reconcile for each batch: rows read = created + merged + rejected + quarantined.
- Every change by staff writes one audit row in the same transaction.
- Limits: 500 columns in a file, 32,000 characters in a cell, 5 GB in one file, 20 GB after decompression.

## Decisions

- **Queue:** the design names Procrastinate. It needs `psycopg`, which has the LGPL-3.0 licence. So `jobs.py` is a small queue on PostgreSQL with `FOR UPDATE SKIP LOCKED`.
- **Contact values:** AES-256-GCM with a key ring from `PL_DATA_KEYS`. A keyed hash (HMAC-SHA256, `PL_HASH_KEY`) does the matching. A cloud key service replaces the key ring when the user selects a cloud.
- **Access and SQL Server:** one Java command reads both and writes `.csv.gz` parts and a manifest in a zip file. The operator uploads that zip. The server never opens an Access file itself.
- **Partitions:** `people`, `companies` and `record_keys` have 64 hash partitions from the start, because a later change needs a full copy.

## Review Focus

1. A file with two columns that have the same header: the screen shows both with their positions, and no value goes to the wrong field (Task 2).
2. A worker stops in the middle of a batch: a new worker continues, and no row is counted or stored two times (Task 5).
3. Two batches with the same person run at the same time: one record results (Task 5).
4. An undo of batch A after batch B changed the same person: the values of B stay (Task 5).
5. A small zip file that becomes 100 GB, or a zip entry with the name `../../x`: the import stops with a clear reason (Task 2).

## File map

```
services/core/src/prooflead/imports/
  readers.py    file -> tables of raw rows            Task 2
  mapping.py    profile, suggestions, conflict check  Task 2
  normalise.py  raw values -> one clean record        Task 3
  titles.py     title -> seniority, department, rank  Task 3
  models.py  service.py  routes.py                    Task 4
  load.py       records, merge, undo                  Task 5
services/core/src/prooflead/{jobs,crypto,worker}.py   Task 1
services/core/migrations/versions/{0006_records,0007_imports}.py
tools/connector/                                      Task 6
apps/web/components/admin/imports/  pages/admin/imports/  Task 7
```

---

### Task 1: Records, contact encryption and job queue

**Files:** Create `crypto.py`, `jobs.py`, `worker.py`, `migrations/versions/0006_records.py`, `tests/{test_crypto,test_jobs,test_records}.py`; modify `config.py`, `compose.yaml`, `scripts/local-secrets.sh`, `.env.example`, `.env.production.example`

**Interfaces:**
- Produces: `ContactCipher(keys: dict[int, bytes], hash_key: bytes)` with `seal(value: str) -> bytes`, `open(data: bytes) -> str`, `digest(kind: str, value: str) -> bytes` (32 bytes)
- Produces: `async enqueue(session, kind: str, payload: dict[str, Any], *, unique: str | None = None) -> int`; `class Queue(database, handlers: dict[str, Handler], lease_seconds=60, max_attempts=5)` with `async run_one() -> bool`; `Handler = Callable[[Job], Awaitable[None]]`; `Job(id: int, kind: str, payload: dict[str, Any], attempt: int)`
- Tables: `companies`, `people` (both by hash of `id`, 64 partitions), `record_keys(kind, digest, entity, record_id, batch_id)` with the primary key `(digest, kind)`, `company_closure(ancestor_id, descendant_id, depth)`, `jobs`

- [ ] **Step 1: Write failing tests**
  - `seal` gives different bytes for the same value two times, and `open` returns the value. One changed byte raises an error. An old key ID still opens after a new key is added. `digest("email", x) != digest("phone", x)`.
  - Production does not start without `PL_DATA_KEYS` and `PL_HASH_KEY`.
  - A normal user session sees 0 rows in `people`, `companies`, `record_keys` and `jobs`.
  - Two workers and 50 jobs: each job runs one time. A job with an expired lease runs again. A job that fails 5 times has the status `failed`, and its error is only the exception type.
  - `enqueue` rolls back with its transaction. A second `enqueue` with the same `unique` value returns the first ID.
- [ ] **Step 2: Run** them and see them fail. **Step 3: Implement.** **Step 4: Run** all core tests. **Step 5: Commit** `add records, contact encryption and a job queue`

### Task 2: File readers and mapping

**Files:** Create `imports/{__init__,readers,mapping}.py`, `tests/{test_readers,test_mapping}.py`; modify `pyproject.toml`, `uv.lock`

**Interfaces:**
- Consumes: `HEADER_NAMES`, `ASK_FIRST`, `normal()` from `fields/header_names.py`; `FieldType`; `clean_text`
- Produces in `readers.py`:
  - `Row(number: int, values: list[str | None], error: str | None)`; `Table(name: str, headers: list[str], rows: Callable[[], Iterator[Row]])`
  - `open_tables(path: Path, filename: str, limits: Limits = Limits()) -> list[Table]`; `Limits(columns=500, cell_chars=32_000, total_bytes=20 * 1024**3, entries=1000)`; `class BadFile(Exception)` with `code: str`
- Produces in `mapping.py`:
  - `MapField(key: str, label: str, entity: str, type: str, synonyms: list[str])`
  - `ColumnProfile(position: int, header: str, fill_rate: float, distinct: int, shapes: list[str], examples: list[str])`; `profile(table: Table, sample: int = 1000) -> list[ColumnProfile]`
  - `Suggestion(position: int, key: str | None, score: int, choices: list[str])`; `suggest(profiles, fields: Sequence[MapField]) -> list[Suggestion]`
  - `Action = Literal["map", "ignore", "split_name", "join", "constant", "undecided"]`; `Transform = Literal["none", "date_dmy", "date_mdy", "country_default", "lookup"]`
  - `MapItem(position: int | None, action: Action, key: str | None, transform: Transform = "none", argument: str | dict[str, str] | None = None, order: int = 0)` as a Pydantic model
  - `problems(items: Sequence[MapItem], headers: Sequence[str], fields: Sequence[MapField]) -> dict[str, str]`; `fingerprint(headers: Sequence[str]) -> str`; `apply(items: Sequence[MapItem], row: Row) -> dict[str, str]`

- [ ] **Step 1: Write failing reader tests**
  - CSV with a comma, semicolon, tab or bar as separator; UTF-8 with a BOM, UTF-16 and Windows-1252; quoted line breaks. A row with too many cells has the error `cell_count`, and the next rows are still correct. Short rows get `None`.
  - XLSX with two sheets gives two tables. A number cell `9876543210.0` becomes `9876543210`. A date cell becomes `2026-12-24`. Parquet gives text values in the same form.
  - `.gz` and `.zip` files work. A zip entry with `..`, an absolute path or an encrypted entry raises `BadFile("unsafe_archive")`. A zip in a zip raises the same code. Decompression over the limit raises `BadFile("too_large")` before the disk is full.
  - A file with an incorrect extension, an empty file and 501 columns raise `unreadable`, `empty` and `too_many_columns`.
  - A CSV file of 200,000 rows needs less than 100 MB of additional memory.
- [ ] **Step 2: Write failing mapping tests**
  - Each name in `HEADER_NAMES` suggests its key with a score of 95 or more. Each name in `ASK_FIRST` gives `key=None` and its choices, also when values match a pattern.
  - A column `F7` with `linkedin.com/in/` values suggests `person_linkedin_url`; `linkedin.com/company/` suggests `company_linkedin_url`; email values suggest `primary_email` with a score below 90.
  - Two columns with the same header, or two columns for one key: only the better one has the suggestion, and `problems` names both positions if the operator selects one key two times.
  - `undecided`, an unknown key, a position that does not exist and a missing person or company identity each give a problem. A `split_name` that also maps `first_name` gives a problem.
  - `fingerprint` ignores case, spaces and marks, but not the order or the number of columns.
  - `apply` does each transform. `date_dmy` changes `05/12/2026` to `2026-12-05`.
- [ ] **Step 3: Run** and see them fail. **Step 4: Implement.** **Step 5: Run.** **Step 6: Commit** `add file readers and one-to-one mapping`

### Task 3: Cleaning and title hierarchy

**Files:** Create `imports/{normalise,titles}.py`, `tests/{test_normalise,test_titles}.py`; modify `pyproject.toml`, `uv.lock`

**Interfaces:**
- Produces in `titles.py`: `TitleClass(normalised_title: str | None, job_specialty: str | None, sub_department: str | None, department: str | None, job_function: str | None, seniority: str, seniority_rank: int, management_level: str, board_member: bool)`; `classify(title: str | None, country: str | None, employees: int | None = None) -> TitleClass`
- Produces in `normalise.py`:
  - `Clean(person: dict[str, object], company: dict[str, object], keys: list[MatchKey], flags: list[str], reject: str | None)`; `MatchKey(kind: str, value: str, entity: str)` with the kinds `email`, `linkedin`, `phone_name`, `name_company_city`, `domain`, `company_linkedin`, `cin`, `company_name_country`
  - `clean_record(values: dict[str, str], types: dict[str, tuple[str, str]]) -> Clean`; `types` gives entity and field type for each key
  - `company_match_name(name: str) -> str`; `canonical_linkedin(url: str) -> tuple[str, str] | None`; `parse_phone(raw: str, country: str | None) -> Phone | None` with `Phone(e164, extension, line_type, status)`

- [ ] **Step 1: Write failing title tests.** All rows of the table in spec section 5.2 pass. `Executive` has rank 8 in India. `General Manager` is rank 5 in India and rank 6 in the US. `Managing Director` is rank 2 in India. `Assistant to the CEO` is not C-level. `VP Sales & Marketing`, `Sr. Mgr - IT Infra` and `Head HR` get the correct seniority and department. An empty title and a title in a different script have rank 10.
- [ ] **Step 2: Write failing cleaning tests** for S-E01 to S-E06, S-E08, S-E13 and S-E15. Include: a mononym is good; `Dr` goes to `honorific`; `R. K. Sharma` keeps its text; a role address and a free domain get a flag and make no `email` key for a role address; India accepts `+91`, `91`, `0` and 10 digits that start with 6 to 9; repeated digits are refused; a number without a country has the status `unknown`; `Acme Pvt Ltd` and `ACME Private Limited` have the same match name; `test@test.com`, `N/A` and `xxx` are refused; a row without a person and a company has `reject="no_identity"`.
- [ ] **Step 3: Write a property test:** `clean_record` never raises for any text, and no error text contains the raw value.
- [ ] **Step 4: Run** and see them fail. **Step 5: Implement.** **Step 6: Run.** **Step 7: Commit** `add cleaning rules and the title hierarchy`

### Task 4: Import batches and API

**Files:** Create `imports/{models,service,routes}.py`, `migrations/versions/0007_imports.py`, `tests/test_imports.py`; modify `app.py`, `storage.py`

**Interfaces:**
- Tables: `import_batches(id, filename, size_bytes, table_name, source_name, source_class, source_date, priority, status, mapping jsonb, counts jsonb, checkpoint, error_code, version, created_by, created_at)`, `import_templates(fingerprint pk, name, mapping, version)`, `import_rejects(batch_id, row_number, reason, column_position)`, `review_pairs(id, left_id, right_id, reason, status)`
- Status: `uploading -> profiling -> mapping -> dry_run -> ready -> running -> done`, and `failed`, `undoing`, `undone`
- Routes, for `superadmin` and `operations`: `POST /v1/admin/imports`, `PUT .../{id}/parts/{n}` (raw bytes, 1.5 MB maximum, because the proxy permits 2 MB), `POST .../{id}/complete`, `GET /v1/admin/imports`, `GET .../{id}`, `PUT .../{id}/mapping`, `POST .../{id}/dry-run`, `POST .../{id}/start`, `POST .../{id}/undo`, `GET .../{id}/rejects`

- [ ] **Step 1: Write failing tests.** A repeated part replaces the same part. A missing part gives 409 `parts_missing`. `start` gives 422 with the open conflicts, also if the screen did not show them. `start` before a dry run of the same mapping version gives 409 `dry_run_needed`. A known fingerprint fills the mapping. A `support` user gets 403. An undo needs a reason. Example values are only in the answer of `GET .../{id}` and are not in the database.
- [ ] **Step 2 to 5:** see them fail, implement, run all core tests, commit `add import batches`

### Task 5: Load, merge and undo

**Files:** Create `imports/load.py`, `tests/test_load.py`; modify `worker.py`

**Interfaces:**
- Consumes: Tasks 1 to 4. Produces: `async run_batch(database, storage, cipher, batch_id: UUID, *, dry: bool, chunk: int = 1000) -> Counts`; `async undo_batch(database, batch_id: UUID) -> int`; `Counts(read, created, merged, rejected, quarantined)`
- Table `field_values(record_id, field_key, batch_id, value, source_date, priority)` keeps the value of each batch. The visible row takes the winner: newest `source_date`, then highest `priority`, then longest value. List fields join their values.

- [ ] **Step 1: Write failing tests.** The match table of spec section 4.3, one test for each row. The five lines of Review Focus that name this task. Counts reconcile for 5,000 generated rows with 10% duplicates. A dry run reads 10,000 rows and writes no record. Two strong keys that point to two records merge them; a disagreement makes a review pair. The company goes to one record by CIN, domain, LinkedIn URL, then name with country. A second import of the same file creates 0 records. Contact values are not readable in the tables.
- [ ] **Step 2 to 5:** see them fail, implement, run all core tests, commit `load, merge and undo imports`
- [ ] **Step 6: Measure** 100,000 rows in this codespace. Record rows for each second in `HANDOFF.md`.

### Task 6: Connector for Access and SQL Server

**Files:** Create `tools/connector/{pom.xml,README.md,src/main/java/app/prooflead/connector/*.java,src/test/java/...}`; modify CI

**Interfaces:**
- Produces: `java -jar connector.jar access FILE --out OUT.zip [--table NAME]...` and `java -jar connector.jar sqlserver --host H --database D --user U --out OUT.zip --table SCHEMA.NAME...`. The password comes from the terminal or `PL_SOURCE_PASSWORD`, and never from an argument.
- The zip has `manifest.json` (`{"format": 1, "tables": [{"name", "parts": [], "rows", "columns": [{"name", "type"}]}]}`) and the parts `NAME/00001.csv.gz` in UTF-8 with a header in each part.
- `readers.open_tables` must accept this zip and give one table for each entry of the manifest. Task 2 has a test with a small zip in this form.

- [ ] **Step 1: Write failing tests.** An Access 2000 `.mdb` and an Access 2010 `.accdb` that the test makes with Jackcess give the same rows. Unicode, dates, decimals, yes/no, empty values and line breaks are correct. A linked table is skipped with a message. An encrypted file gives a clear error. SQL Server statements are only `SELECT`; names are quoted, also with `]`. A restart continues after the last complete part.
- [ ] **Step 2 to 4:** see them fail, implement, commit `add the connector for Access and SQL Server`

### Task 7: Import screens

**Files:** Create `apps/web/pages/admin/imports/{index,[id]}.tsx`, `apps/web/components/admin/imports/*`, `apps/web/lib/admin/imports.ts`, tests; modify `lib/admin/areas.ts`

- [ ] **Step 1: Write failing browser tests.** Upload a CSV file; see header, samples, suggestion and score for each column; two columns with one field show a conflict and block the start; correct it; see the dry run; start; see counts that reconcile; undo with a reason. An upload continues after one failed part. The page works with the keyboard and at 360 px.
- [ ] **Step 2 to 4:** see them fail, implement, run the web gate, commit `add the import screens`

### Task 8: Release check

- [ ] Add an import to `scripts/check-production.sh`: upload, map, start and undo with the real images. Add the worker to `compose.yaml` with a memory limit of 512 MB.
- [ ] A new reviewer reads the full branch. Correct critical and important findings. Run all gates. Update `HANDOFF.md`.

## Not in this release

Direct bucket folders, the connector upload to the bucket, manual split of records, and the hierarchy screen come after Task 8, in a second data plan. The speed work for 100 million rows (staging tables and parallel partitions) needs the measurement of Task 5 first.
