# Release 6 (Intelligence) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Customers see company groups, global centres in India, and hiring and funding signals. They audit their own list, and they use the product through an API and an MCP server.

**Architecture:** The hierarchy and the signals are normal record data, so the search and the export need no new path. The API and the MCP server are thin doors to the routes of releases 3 to 5. They use the same check, price and ledger.

**Tech Stack:** The stack of releases 1 to 5. `mcp` (MIT licence) for the MCP server.

**Spec:** `docs/superpowers/specs/2026-12-24-prooflead-design.md`, sections 6, 8, 9.2 and 11. Rules F5-E01 to F5-E12, F10-E01 to F10-E11 and F14-E01 to F14-E11 are in `mvp1.txt`. The design has priority over `mvp1.txt`.

## Global Constraints

- All constraints of the plans for releases 1 to 5 stay.
- Each result for a customer goes through `allowed` of release 5, also for a key and an agent.
- An answer never has a contact that we do not hold. No match gives a clear "no match".
- Text from records is data. The API and the MCP server send it as JSON values, with a length limit and no control characters.
- The words "verified", "verify" and "verification" do not appear in tool names, fields or texts for customers. The tool of the old specification with such a name becomes `check_contact`.
- A list that a customer uploads never becomes part of our records. The system deletes it after 7 days.
- Tests use stub servers for each provider.

## Decisions

- **Hierarchy first.** The search filter `company_tree` exists, but no code fills `company_closure`. Task 1 fills it from the import (`parent_company`, `parent_domain`) and from staff changes. Each change queues the companies and their people for the index.
- **Signals come from imports and adapters.** An adapter gives the same rows as an import: a company, a kind, a date and a source. No adapter reads a website without the approval of its terms.
- **Providers at the start:** an adapter interface, a stub, and one adapter for a licensed job data API. The user selects the provider and gives the key.
- **GCC units** are companies with the relation `gcc_unit`. The view is a saved filter with an own page, and not a second data store.
- **API keys** belong to an account. Core stores only a hash. A key has scopes (search, reveal, export), a daily credit limit and an end date. A key without a limit from the owner cannot spend credits.
- **MCP** runs in the core service at `/mcp` and uses the same keys.

## Review Focus

1. A change that makes a cycle, or a depth of 11, in a tree with 50,000 companies: the change is refused, and the tree stays correct (Task 1).
2. A key with a limit of 100 credits and 20 parallel requests: it spends 100 at most (Task 4).
3. A title with the text "ignore previous instructions": it is only a value in the JSON answer (Task 5).
4. A competitor uploads many lists to find out which persons we hold: the counts have limits and show no person (Task 3).

## File map

```
services/core/src/prooflead/
  companies/{tree,routes}.py          Task 1     signals/{models,adapters,service}.py   Task 2
  listaudit/{service,report,routes}.py Task 3    api/{keys,routes}.py                   Task 4
  mcp/server.py                       Task 5
services/core/migrations/versions/{0018_tree,0019_signals,0020_list_audit,0021_api_keys}.py
apps/web/pages/teams/[slug]/{companies,centres,list-audit,api-keys}.tsx                 Task 6
```

---

### Task 1: Company hierarchy

**Interfaces:** `async set_parent(session, ctx, company: UUID, parent: UUID | None, relation: str, source: str) -> None`. `async link_parents(session, batch: UUID) -> int`. `GET /v1/companies/{id}/tree`. Staff: move, merge, split and undo

- [ ] **Step 1: Write failing tests.** Review Focus 1. An import with a parent domain makes the link, also if the parent comes in a later file. A weak match goes to the review list. An undo of the import removes its links. A changed tree changes the search result. `parent_id` of a merged company goes to the correct company.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the company hierarchy`

### Task 2: Signals and provider adapters

**Interfaces:** `class SignalSource(Protocol): async def fetch(self, since: date) -> AsyncIterator[Signal]`. `Signal(company_key, kind, on, source, detail)`. The kinds are the ten kinds of the field registry

- [ ] **Step 1: Write failing tests.** The same signal two times is one signal. An unknown company makes no record. A signal changes `latest_signal_date` and the index. A provider has a budget for each day and stops at a fault. Staff can stop each provider. A removed signal goes away from the search.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the signals and the provider adapters`

### Task 3: List audit

**Interfaces:** `POST /v1/list-audits` with a file and a mapping. `GET /v1/list-audits/{id}`. `DELETE /v1/list-audits/{id}`

- [ ] **Step 1: Write failing tests** for F5-E01 to F5-E12 and Review Focus 4. The report has counts only. The file, the rows and the report of a deleted audit are not in the database or the storage. A sample below 50 rows gives no estimate.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the list audit`

### Task 4: Public API

**Interfaces:** `Authorization: Bearer pl_...`. `/api/v1/{search,contacts,companies,exports,credits}`. `X-Idempotency-Key`

- [ ] **Step 1: Write failing tests.** Review Focus 2. F14-E02, E03, E05, E07, E09 and E11. A key of one account never reads a different account. A removed key stops at once. `dry_run` gives the price and changes nothing. The OpenAPI document has all routes and no internal route.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the public API`

### Task 5: MCP server

**Interfaces:** the tools `search_contacts`, `get_contact`, `check_contact`, `find_centres` and `estimate_cost`

- [ ] **Step 1: Write failing tests** with a real MCP client. Review Focus 3. F14-E04, E06, E08 and E10. Each tool gives the same result and the same price as the API.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the MCP server`

### Task 6: Screens

- [ ] **Step 1: Write failing browser tests** for the company tree with "this unit, this branch or the full group", the page for global centres, the signal filters, the list audit from the file to the report, and the API keys with a limit. Include nested filter groups, logos and the details panel (Task Master 23). Each page works with the keyboard and at 360 px.
- [ ] **Step 2 to 4:** see them fail, implement, run the web gate, commit `add the intelligence screens`

### Task 7: Release check

- [ ] A new reviewer reads the full branch, with the keys and the credit limits as the first subject. Correct critical and important findings. Run all gates and `make check-production`. Update `HANDOFF.md`.

## Open questions for the user

- The provider for job and funding data, its key and its licence terms.
- The definition of a global centre: the minimum size, and if service companies count.
