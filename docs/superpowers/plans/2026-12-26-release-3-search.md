# Release 3 (Search) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A customer finds persons and companies with a sentence or with filters. The customer sees a table with masked contact values, and saves the search as a view.

**Architecture:** PostgreSQL is the source. A worker copies active records to OpenSearch. The core service changes a filter tree into an OpenSearch query. The browser never sends an OpenSearch query.

**Tech Stack:** OpenSearch 3.10, `httpx2` for the calls (no new client library), FastAPI, the queue in `jobs.py`, Next.js, TanStack Table and Virtual, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-24-prooflead-design.md`, sections 5.2, 6 and 6.1. Rules INV-8 and F7-E07 are in `mvp1.txt`.

## Global Constraints

- All constraints of the plans for releases 1 and 2 stay.
- The index never holds an email address or a phone number, not even as a hash. It holds only flags, for example `has_mobile_phone`, and the status fields.
- Customers see masked contact values only. No route of this release gives a full value.
- A removed or merged record is not in the index. If the suppression check is not available, the search gives an error and not a result.
- Each filter key must be an active field with `filterable`. Each sort key must have `sortable`. Each column must have `visible`.
- The text that a customer sees never says "verified", "verify" or "verification" about contact data.
- Page numbers show the first 10,000 results only. One request returns 25, 50 or 100 rows.
- A search is not in a log as text. The log has the time, the number of filters and the result size.
- OpenSearch needs 1.2 GB of memory in this codespace. Do not run it at the same time as a web build.

## Decisions

- **Two indexes:** `people` (with the main company fields in each document) and `companies`. A change of a company adds its people to the index queue in groups.
- **Index queue:** the table `index_queue(entity, record_id, queued_at)` gets a row in the same transaction as the record. The worker reads it in groups of 1,000 and deletes a row only after OpenSearch accepted the document.
- **Blue/green:** the alias `people` points to `people_v1`. A new mapping makes `people_v2`, fills it, and then moves the alias.
- **Version conflicts:** each document has an external version from `changed_at`. So an old copy never replaces a new one.
- **Groq:** the user adds the key later. The rules parser works without it, and it is the part that the tests use.

## Review Focus

1. A stop of the worker between OpenSearch and PostgreSQL: the record is copied again, and no record is missing (Task 1).
2. An undo of an import: the records leave the index (Task 1).
3. A filter tree with an archived field, an unknown operator, 4 levels or 10,001 values. The answer is 422 with the place of the fault, and OpenSearch gets no query (Task 2).
4. A text such as `*`, `{"match_all":{}}` or a very long text in a filter value: it is only a value (Task 2).
5. A page change while an import runs: no row comes two times (Task 3).

---

### Task 1: Index and copy

**Files:** Create `services/core/src/prooflead/search/{__init__,client,mapping,copy}.py`, `migrations/versions/0008_index_queue.py`, `tests/test_index.py`. Modify `imports/load.py`, `worker.py`, `config.py`, `compose.yaml`

**Interfaces:**
- `SearchClient(url: str)` with `async request(method, path, body=None) -> dict[str, Any]`. `class SearchDown(Exception)`
- `index_body(fields: Sequence[FieldDef], entity: Entity) -> dict[str, Any]`. `document(row, fields) -> dict[str, Any]`
- `async copy_some(database, client, limit: int = 1000) -> int`. `async rebuild_index(database, client, entity: Entity) -> str`

- [ ] **Step 1: Write failing tests** with real OpenSearch. A load, a second load, a merge and an undo each give the correct documents. No document has a contact value. Review Focus 1 and 2. A new field works without a rebuild. A rebuild keeps the old index in use until its end.
- [ ] **Step 2 to 4:** see them fail, implement, run. **Step 5:** commit `copy records to the search index`

### Task 2: Filters

**Files:** Create `search/{filters,query}.py`, `tests/{test_filters,test_query}.py`

**Interfaces:**
- `Rule(field: str, op: Op, values: list[str] = [], exclude: bool = False, match: Literal["any", "all"] = "any")`
- `Group(all: list[Rule | Group] | None, any: list[Rule | Group] | None)`. 3 levels at most
- `Op = Literal["is", "contains", "phrase", "starts_with", "known", "unknown", "between", "before", "after"]`
- `problems(tree: Group, fields) -> dict[str, str]`. `to_query(tree: Group, fields) -> dict[str, Any]`

- [ ] **Step 1: Write failing tests** for each operator and each field type. Also test exclusion, lists with any and all, and Review Focus 3 and 4. A seniority filter for "Director" uses the rank. A company hierarchy filter includes all companies below the selected one.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the filters`

### Task 3: Search API

**Files:** Create `search/routes.py`, `tests/test_search.py`. Modify `app.py`, `views/routes.py`

**Interfaces:**
- `POST /v1/search/{entity}` with `{filters, columns, sort, size, cursor}` gives `{rows, total, exact, cursor}`. The service signs the cursor. It holds the point in time and the last sort values
- `POST /v1/search/{entity}/counts` gives the number for each value of up to 10 fields. `POST /v1/search/{entity}/total` gives the exact number
- `GET /v1/search/{entity}/fields` gives the fields that this account can use, with type and operators

- [ ] **Step 1: Write failing tests.** Each member of a team can search. An account without a plan for a field gets 422 for that field. Masked values such as `a•••@acme.example` have a length that does not show the real one. A changed cursor gives 400. A cursor of a different account gives 400. OpenSearch down gives 503 with `search_unavailable`. Two accounts cannot see the views of each other. Review Focus 5.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the search API`

### Task 4: Sentence to filters

**Files:** Create `search/sentence.py`, `tests/test_sentence.py`

**Interfaces:** `parse(sentence: str, fields, taxonomy) -> Parsed(filters: Group, rest: list[str])`. `POST /v1/search/{entity}/sentence`

- [ ] **Step 1: Write failing tests** with 60 sentences, for example "CTOs of fintech companies in Pune with more than 200 employees". A word that the parser does not know is in `rest`, and the screen shows it. The parser never makes a filter that `problems` refuses.
- [ ] **Step 2 to 4:** see them fail, implement the rules parser, run.
- [ ] **Step 5:** add the Groq adapter behind the same interface, with a stub server in the tests. A slow or incorrect answer uses the rules parser. The request has only the sentence and the list of fields.
- [ ] **Step 6:** commit `change a sentence into filters`

### Task 5: Search screen

**Files:** Create `apps/web/pages/teams/[slug]/search.tsx`, `apps/web/components/search/*`, `apps/web/lib/search/*`, `tests/e2e/search.spec.ts`

- [ ] **Step 1: Write failing browser tests** for the Query design in `docs/design/ui-options.html`. Write a sentence, edit a filter token, see live counts, sort, choose and pin columns, change the page size, save a view, open it again. The LinkedIn icon opens the stored URL in a new tab with `noopener`. The page works with the keyboard and at 360 px. An error of the search shows a retry.
- [ ] **Step 2 to 4:** see them fail, implement, run the web gate, commit `add the search screen`

### Task 6: Release check

- [ ] Load 1,000,000 synthetic records in groups, if the disk has 6 GB free. Else use 200,000. Record the p95 of 200 filtered searches. The target is 800 ms.
- [ ] Add a search to `scripts/check-production.sh`. Set the memory of OpenSearch in `compose.production.yaml`.
- [ ] A new reviewer reads the full branch. Correct critical and important findings. Run all gates. Update `HANDOFF.md`.

## Not in this release

Reveal and export of full values, credits and the email provider icons come in release 4. The suppression list comes in release 5. This release has the check in one function that release 5 fills.
