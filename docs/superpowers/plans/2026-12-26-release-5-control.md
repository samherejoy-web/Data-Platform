# Release 5 (Control) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person who opts out is never in a result, a file or a receipt again. Closed markets are not sold. Staff control customers, suppression, markets and jobs from the panel.

**Architecture:** One function answers the question "can this account get this record now?". Search, reveal, export and receipts call it. It reads the global suppression, the suppression list of the account and the market gates in PostgreSQL. If it cannot answer, the caller gets an error and no record.

**Tech Stack:** The stack of releases 1 to 4. No new library.

**Spec:** `docs/superpowers/specs/2026-12-24-prooflead-design.md`, sections 6, 9 and 10. Rules INV-1, INV-5, INV-8, F7-E01 to F7-E15 and F9-E01 to F9-E08 are in `mvp1.txt`. The design has priority over `mvp1.txt`.

## Global Constraints

- All constraints of the plans for releases 1 to 4 stay.
- A suppression entry holds only a keyed hash and its kind. Nobody can read the email address, the phone number or the name from it.
- Nobody can delete a suppression entry. A reversal is a new row, and it needs a second person.
- If the check does not work, no record goes out (F7-E07). A market that is not known is closed.
- The check runs again at the delivery of each record, not only at the search.
- The public opt-out page never tells if we hold data about a person.
- Each staff change writes one audit row in the same transaction.

## Decisions

- **One check.** `_visible` of the search becomes `allowed(session, account, entity, ids)` in `control/check.py`. No other code reads records for a customer. A test searches the source for other readers.
- **Removal from the index.** A new entry finds its records with `record_keys`. It queues them for the index in the same transaction. The status of the record stays, and the index document goes away.
- **Import.** The import still loads a suppressed record only as hashes for the match, and it never becomes active (F7-E05). A new entry thus works for old and new files.
- **Opt-out page.** The person gets a link by email and confirms it. For a phone number, support staff do the check by hand, because no SMS service exists.
- **Account list.** An account can add its own list of emails, phones and domains. It hides records only from that account.
- **Markets at the start.** India and the United States are open. All other countries and the unknown country are closed for persons. Company data without a person stays open.
- **View as customer.** Staff see the screens of a customer for 30 minutes, read only, with a banner. Each start has a reason and an audit row.

## Review Focus

1. An entry arrives between the price and the delivery of an export: the record does not go out, and it costs nothing (Task 1).
2. A person has two emails, and only one is in the request: the full merged person goes away (Task 1).
3. A restore of an old backup: all newer entries work before the site opens (Task 2).
4. An Indian phone number and a location in Germany: the closed market wins (Task 3).
5. A staff member in the "view as customer" mode tries to spend credits (Task 4).

## File map

```
services/core/src/prooflead/control/
  check.py  suppression.py  gates.py  models.py  routes.py  public.py     Tasks 1 to 3
services/core/src/prooflead/panel/{customers,jobs,overview}.py             Task 4
services/core/migrations/versions/{0015_suppression,0016_gates,0017_panel}.py
apps/web/pages/opt-out.tsx  components/admin/{suppression,gates,customers,jobs}/   Task 5
scripts/{suppression-export,suppression-replay}.sh                          Task 2
```

---

### Task 1: Suppression

**Interfaces:** `async allowed(session, account: str, entity: Entity, ids) -> dict[UUID, Mapping]`. `async suppress(session, ctx, keys: list[Key], source: str, reason: str) -> int`. `async reverse(session, ctx, entry_id) -> None`. Routes `/v1/admin/suppression` (list, add, file, reverse) and `/v1/suppression` for the list of an account

- [ ] **Step 1: Write failing tests.** Review Focus 1 and 2. F7-E01, E02, E04, E05, E06, E07, E11 and E14. An export, a reveal, a count, a total and a receipt never show a suppressed person. Two accounts do not see the lists of each other. A file of 100,000 entries loads in less than one minute.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the suppression lists`

### Task 2: Opt-out page and backup

**Interfaces:** `POST /v1/public/opt-out` with an email. `POST /v1/public/opt-out/confirm` with the token of the link

- [ ] **Step 1: Write failing tests.** The answer is the same for a known and an unknown address. A token works one time and for 48 hours. The limits for one address and one IP address hold. F7-E13. The restore script stops if the replay of the entries fails (Review Focus 3).
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the opt-out page and the replay after a restore`

### Task 3: Market gates

**Interfaces:** `gate_open(gates, plan, country, field_class) -> bool`. `market_of(record, company, phones) -> str`. Routes `/v1/admin/gates`

- [ ] **Step 1: Write failing tests.** Review Focus 4. F9-E01, E02, E03, E05 and E07. A change of a gate works at the next request, also for an open export. Totals and counts have only open markets.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the market gates`

### Task 4: Customers, jobs and overview

**Interfaces:** `/v1/admin/customers` (search, one, approve, suspend, limits). `/v1/admin/jobs` (list, start again). `POST /v1/admin/search/rebuild`. `GET /v1/admin/overview`. `POST /v1/admin/view-as`

- [ ] **Step 1: Write failing tests.** Each staff role has only its rights: support cannot change credits, and finance cannot read contact values. Review Focus 5. The overview needs less than 300 ms with 100,000 ledger rows. A started job does not run two times.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add customers, jobs and the overview to the panel`

### Task 5: Screens

- [ ] **Step 1: Write failing browser tests** for the opt-out page, the suppression list with a file and a reversal by a second person, the gates with a confirmation, the customer page, the job list and the overview. Each page works with the keyboard and at 360 px.
- [ ] **Step 2 to 4:** see them fail, implement, run the web gate, commit `add the control screens`

### Task 6: Release check

- [ ] A nightly job compares the index with `allowed` for a sample, and it reports a difference (INV-8).
- [ ] Add an opt-out and a replay after a restore to `scripts/check-production.sh`.
- [ ] A new reviewer reads the full branch, with INV-1 and INV-5 as the first subject. Correct critical and important findings. Run all gates. Update `HANDOFF.md`.

## Open questions for the user

- The public contact address for opt-out and correction requests, and who answers them.
- The California DROP system needs a registration of the business as a data broker. A lawyer must decide if this is necessary before the launch. Release 5 does not connect to DROP.
- F9-E04 asks for a check of buyers against sanctions lists. Release 5 has only a list of refused countries. A lawyer must decide if more is necessary.
