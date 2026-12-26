# Release 4 (Money) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A customer buys credits, sees full contact values, exports records, gets a receipt, and gets credits back for a hard bounce.

**Architecture:** The core service owns all money. A ledger in PostgreSQL that only grows holds each credit change. The worker makes exports in groups of 500 records. Each group charges and delivers in one transaction. Stripe and Razorpay send signed events to the core service through the web proxy.

**Tech Stack:** FastAPI, SQLAlchemy 2, PostgreSQL, `httpx2` for Stripe, Razorpay and Reacher (no vendor library), `dnspython` (ISC licence) for MX records, `openpyxl` (MIT licence) for Excel files, Next.js, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-24-prooflead-design.md`, sections 6.1, 7, 8, 10. Rules INV-1 to INV-7, F2-E01 to F2-E12, F3-E01 to F3-E20 and F8-E01 to F8-E05 are in `mvp1.txt`. The design has priority over `mvp1.txt`.

## Global Constraints

- All constraints of the plans for releases 1, 2 and 3 stay.
- A credit is an integer. A price in money is an integer in the smallest unit (cent or paisa). No code uses a decimal fraction for money.
- The balance is always the sum of the ledger, and it is never negative (INV-2). The database refuses a negative balance, not only the code.
- A ledger row never changes and nobody can delete it. A correction is a new row.
- Each charged credit has one delivered record (INV-3). Each delivery has one receipt from the same transaction (INV-4). A credit return is never more than the charge, and only one time for each record and account (INV-7).
- Each request that moves credits has an idempotency key. The same key with the same body gives the same answer. The same key with a different body gives 409.
- An event of a payment provider counts one time, in any order and with any number of repeats. The signature check uses the raw bytes.
- Logs, errors, job rows and audit rows hold no contact values and no payment data.
- Interface text, exports, receipts and emails never say "verified", "verify" or "verification" about contact data.
- Tests use stub servers for Stripe, Razorpay, Reacher and DNS. No test calls the internet.

## Decisions

- **Core owns payments.** The Stripe code of the template in `apps/web` goes away. A payment and its credits are then in one transaction. The path `/v1/webhooks/{stripe,razorpay}` needs no token, because the signature is the proof.
- **Lots.** Credits expire at different times. So each grant makes a lot with an end time. A charge uses the lot with the earliest end first. The end of a lot writes an `expire` row.
- **Reservation.** An export reserves its largest price in a row of `credit_holds`. Available credits = balance minus open holds. A reveal charges at once and has no hold.
- **Plans.** `plan_versions` works as `rate_versions` does: a version with a start time, that never changes. It holds the order of plans, monthly credits, prices in INR and USD, and packs. `min_plan` of a field uses this order.
- **Pinned price.** An export keeps the IDs of the rate version and the plan version that the user confirmed.
- **Email check is optional.** Without `PL_REACHER_URL`, a check gives Unknown. An unknown email is then in the export only if the user selects it. The user has no commercial Reacher licence yet.
- **Suppression.** The function `_visible` stays the one place for the check. Reveal, export and receipt use it. Release 5 fills it.
- **Files.** An export file is in object storage, encrypted by the storage, for 7 days. The link needs a session of the account. The database stores its SHA-256.

## Review Focus

1. Two exports and a reveal use the last credits at the same time: only affordable work passes, and the balance is not negative (Task 1).
2. The worker stops after each possible step of an export: no record is charged two times or delivered without a charge (Task 3).
3. A payment event comes two times, or a refund event comes before its payment event (Task 5).
4. A member with a credit limit, or a user with the role billing, tries to reveal or export (Tasks 2 and 3).
5. A value such as `=HYPERLINK(...)` or `+1...` in an export file: a spreadsheet program shows it as text (Task 3).

## File map

```
services/core/src/prooflead/
  credits/   {models,service,routes}.py   ledger, lots, holds, member limits   Task 1
  plans/     {models,service,routes}.py   plan versions, packs, account plan   Task 1
  delivery/  {models,service,reveal,routes}.py   price, reveal                 Task 2
  exports/   {models,service,run,files,routes}.py   export, file, receipt      Task 3
  checks/    {email,mx,phone}.py          Reacher adapter, MX provider         Task 4
  payments/  {models,service,stripe,razorpay,routes}.py                        Task 5
  bounces/   {models,parse,service,routes}.py                                  Task 6
services/core/migrations/versions/
  0009_credits.py 0010_delivery.py 0011_exports.py 0012_checks.py 0013_payments.py 0014_bounces.py
apps/web/  components/{credits,exports,billing}/  pages/teams/[slug]/{exports,billing}.tsx
           components/admin/{plans,customers}/  pages/admin/{plans,customers}/  Task 7
```

---

### Task 1: Ledger and plans

**Interfaces (other tasks use these):**
- `async grant(session, account: str, credits: int, source: Source, key: str, ends_at: datetime | None) -> int`
- `async hold(session, account: str, credits: int, key: str, user: str) -> uuid.UUID`. `async release(session, hold: uuid.UUID) -> None`
- `async charge(session, account: str, credits: int, key: str, user: str, hold: uuid.UUID | None = None) -> int`
- `async give_back(session, charge_id: int, credits: int, key: str) -> int`
- `async balance(session, account: str) -> Balance(total, held, available, next_expiry)`
- `class NotEnough(ApiError)`: 402 `not_enough_credits`. `class MemberLimit(ApiError)`: 403 `member_limit`
- `async active_plan(session, account: str) -> Plan`. `plan_at_least(plans, have: str, need: str | None) -> bool`
- `GET /v1/credits`, `GET /v1/credits/ledger`, `PUT /v1/credits/limits/{user_id}` (owner). `GET /v1/plans`. Staff: `/v1/admin/plans`, `POST /v1/admin/accounts/{id}/credits`, `PATCH /v1/admin/accounts/{id}`

- [ ] **Step 1: Write failing tests.** Review Focus 1 with 20 parallel tasks. INV-2 after 500 random operations. Expiry order. A lot that expires while a hold is open. The database refuses an update of a ledger row. A staff credit change of more than 10,000 waits for a second person, or for 24 hours if there is one superadmin. A new account gets the free credits one time.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the credit ledger and the plans`

### Task 2: Reveal

**Interfaces:** `POST /v1/reveal` with `{entity, ids (1 to 100), fields, key}` gives `{rows, charged, balance}`. `POST /v1/price` with the same body, or a search, gives the price and no charge. `async price_records(session, account, records, fields, card) -> list[Priced(record_id, credits, reasons)]`

- [ ] **Step 1: Write failing tests.** A record that the account got in the last 12 months costs nothing. A new phone on an earlier record costs only the phone. The free plan gets no phone. A field above the plan gives 422. The company price rounds up for each request. Review Focus 4. A removed record costs nothing and is not in the answer.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add the reveal of contact values`

### Task 3: Export and receipt

**Interfaces:** `POST /v1/exports` with `{entity, search or ids, columns, format: csv|xlsx|json, count, allow_unknown, key, price}`. `GET /v1/exports`, `GET /v1/exports/{id}`, `POST /v1/exports/{id}/cancel`, `GET /v1/exports/{id}/file`, `GET /v1/exports/{id}/receipt`

- [ ] **Step 1: Write failing tests.** F3-E01, E02, E03, E09, E10, E11, E13, E15, E17 and E20, and F8-E01, E02 and E05. Review Focus 2 and 5. An account that is not approved can export 25 records and not more. The receipt has the counts, the reasons, the rate version and the SHA-256 of the file.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add exports and receipts`

### Task 4: Email and phone checks

**Interfaces:** `class EmailCheck(Protocol): async def check(self, address: str) -> Status`. `Status = deliverable | risky | undeliverable | unknown`. `async provider(domain: str) -> Provider`. `line_type(number: str) -> LineType`

- [ ] **Step 1: Write failing tests.** A result is good for 30 days. F3-E04, E05 and E06 with a stub. One mail domain gets at most 2 checks at a time. The MX table gives the correct provider for each name in section 6.1, and a gateway shows its own name. The provider belongs to the company domain. The provider is a filter and an export field.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add email and phone checks`

### Task 5: Payments

**Interfaces:** `POST /v1/payments/checkout` with `{plan or pack, period, key}` gives the address of the provider or the order for Razorpay. `POST /v1/webhooks/{provider}`. `GET /v1/payments`, `POST /v1/payments/cancel`

- [ ] **Step 1: Write failing tests.** Review Focus 3. A bad signature, an old time stamp and a different account give 400 and no change. India uses Razorpay and INR, and the US uses Stripe and USD. A wallet never changes its currency. A failed renewal gives 3 days of grace and then the free plan. A refund or a dispute takes back the remaining credits and never makes the balance negative. The amount and currency of the event must agree with the order.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `add payments with Stripe and Razorpay`

### Task 6: Bounce credits

**Interfaces:** `POST /v1/bounces` with a file gives a report ID. `GET /v1/bounces/{id}` gives accepted, refused and waiting counts with reasons

- [ ] **Step 1: Write failing tests** for F2-E01 to F2-E12. Accounts below 7 days, and accounts above 25 percent in 30 days, wait for staff. One report makes the status Risky. Two independent accounts make it Undeliverable.
- [ ] **Step 2 to 5:** see them fail, implement, run, commit `give credits back for hard bounces`

### Task 7: Screens

- [ ] **Step 1: Write failing browser tests.** Reveal a row, and see the new balance. Export a selection with a price that the user confirms. Follow the progress, download the file and open the receipt. Buy a pack with a stub provider. Report bounces. Staff change a plan with a preview, approve an account and add credits. Each page works with the keyboard and at 360 px.
- [ ] **Step 2 to 4:** see them fail, implement, run the web gate, commit `add the credit, export and billing screens`

### Task 8: Release check

- [ ] Add a reveal and an export to `scripts/check-production.sh`. Remove the Stripe code of the template.
- [ ] A new reviewer reads the full branch, with INV-2, INV-3, INV-4 and INV-7 as the first subject. Correct critical and important findings. Run all gates. Update `HANDOFF.md`.

## Open questions for the user

- The prices in INR and USD, the monthly credits of each plan and the packs. The first version has test values, and staff can change them. **Do not launch with the test values.**
- GST on invoices: the legal name, address and GSTIN of the seller. Release 4 has a receipt for each delivery and no tax invoice.
