# Release 1 (Base) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A running local platform with login, teams, account isolation, a flexible field registry, and a superadmin panel that controls fields, credit rates and the brand.

**Architecture:** A Next.js web app (copied from BoxyHQ SaaS Starter Kit) owns users, teams and sessions in the PostgreSQL schema `public`. A FastAPI service owns all product data in the schema `core`. The browser calls only the web app. The web app calls the core service with a signed token that lives for 60 seconds.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy 2 async, asyncpg, Alembic, Pydantic 2, pytest; Next.js, React, Prisma, NextAuth, Tailwind, shadcn/ui, TanStack Table, Playwright; PostgreSQL 16, OpenSearch, Valkey, SeaweedFS; Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-24-prooflead-design.md`

## Global Constraints

- Text that a customer can see never contains "verified", "verify" or "verification" about contact data. Account email confirmation says "Confirm your email".
- The interface is dark only.
- Every comment, document and commit message uses short, plain sentences (ASD-STE100 style).
- No real personal data in the repository. Test data uses `.example` domains and 555 phone numbers.
- Money and credits are integers. No floating point.
- All times are UTC `timestamptz`. The database supplies the time.
- Logs never contain emails, phones, names, tokens or request bodies.
- Licences for new dependencies: MIT, BSD, Apache-2.0, ISC, MPL-2.0 or PostgreSQL only. Fonts can use OFL-1.1.
- Lock files are committed. Container images have a fixed version tag, never `latest`.
- Python passes `ruff check`, `ruff format --check` and `mypy --strict src`. TypeScript passes `tsc --noEmit` and `eslint`.
- Every state change by staff writes one audit row in the same transaction.
- API errors have the shape `{"error": {"code": str, "message": str, "fields": {name: message}}}`.
- The machine has 2 CPU cores and 7 GB of memory. OpenSearch heap is 512 MB and runs only with the Compose profile `search`.
- Do not push, publish or deploy. Do not edit `mvp.txt` or `mvp1.txt`.

## Review Focus

1. Two staff members edit the same field or draft brand at the same time: the second save gets a 409 and loses no data (Tasks 4 and 6).
2. A pooled database connection keeps the account of the previous request: a request without an account must see zero rows (Task 2).
3. A user leaves a team, but an open browser tab still sends the old team ID: the proxy checks membership on each request and returns 403 (Task 7).
4. An uploaded SVG logo contains a script, an event handler or an external link: the stored file has none of them (Task 6).
5. A rate change starts at a future time: a quote before that time uses the old rates, and a quote after it uses the new rates (Task 5).

## File map

```
compose.yaml  .env.example  Makefile  .github/workflows/ci.yml
services/core/pyproject.toml  uv.lock  Dockerfile  alembic.ini  migrations/
services/core/src/prooflead/
  app.py config.py db.py errors.py auth.py audit.py logging.py
  fields/{models,service,routes,seed}.py
  rates/{models,service,routes}.py
  brand/{models,service,routes,images}.py
  views/{models,routes}.py
services/core/tests/
apps/web/            BoxyHQ copy
apps/web/lib/core/{token,client,origin}.ts
apps/web/lib/staff/{totp,guard}.ts
apps/web/pages/api/core/[...path].ts
apps/web/pages/admin/{index,fields,rates,brand,audit}.tsx
apps/web/components/ui/  components/shell/
```

---

### Task 1: Local stack and core service

**Files:** Create `compose.yaml`, `.env.example`, `Makefile`, `.github/workflows/ci.yml`, `services/core/{pyproject.toml,uv.lock,Dockerfile}`, `src/prooflead/{app,config,errors,logging}.py`, `tests/{conftest,test_health,test_errors,test_logging}.py`

**Interfaces:**
- Produces: `create_app(settings: Settings) -> FastAPI`; `Settings` (pydantic-settings, prefix `PL_`: `database_url`, `migration_database_url`, `redis_url`, `opensearch_url`, `s3_endpoint`, `s3_bucket`, `s3_access_key: SecretStr`, `s3_secret_key: SecretStr`, `token_public_key`, `env: Literal["local","test","staging","production"]`); `ApiError(status: int, code: str, message: str, fields: dict[str,str] | None = None)`
- Produces: Compose services `postgres`, `valkey`, `storage` (SeaweedFS S3 API), `core`, and `opensearch` in profile `search`. All ports bind to `127.0.0.1`. `make up`, `make down`, `make test-core`, `make lint-core`.

- [ ] **Step 1: Write failing tests**
  - `test_live`: `GET /health/live` returns 200 `{"status":"ok"}` with no database.
  - `test_ready_reports_each_dependency`: `GET /health/ready` returns 503 and `{"status":"degraded","checks":{"database":"down",...}}` when the database URL points to a closed port. It answers in less than 3 seconds.
  - `test_unknown_error_hides_detail`: a route that raises `RuntimeError("secret-xyz")` returns 500 with code `internal_error`, and `secret-xyz` is not in the body.
  - `test_validation_error_shape`: an invalid body returns 422 with code `invalid_request` and the field name in `fields`. The rejected value is not in the body.
  - `test_logs_redact`: a log call with keys `email`, `phone`, `authorization`, `token` prints `[redacted]` for each.
  - `test_production_rejects_defaults`: `Settings(env="production")` with a secret from `.env.example` raises an error.
- [ ] **Step 2: Run** `uv run pytest -q`. Expected: FAIL, module not found.
- [ ] **Step 3: Implement.** Logs are JSON with a request ID. The request ID also goes in the `x-request-id` response header.
- [ ] **Step 4: Compose.** Each service has a health check and a memory limit. The core image runs as a non-root user.
- [ ] **Step 5: CI.** One job for each: core lint, core tests with a PostgreSQL service, secret scan (gitleaks), dependency audit (`pip-audit`).
- [ ] **Step 6: Run** `make up`, then `curl -s localhost:8000/health/ready`. Expected: `"status":"ok"`. Run `make test-core lint-core`. Expected: all pass.
- [ ] **Step 7: Commit** `add local stack and core service`

### Task 2: Database, account isolation and audit log

**Files:** Create `db.py`, `audit.py`, `views/{models,routes}.py`, `migrations/`, `tests/{test_isolation,test_audit,test_views}.py`

**Interfaces:**
- Produces: `Database.session(ctx: AccessContext) -> AsyncContextManager[AsyncSession]`, one transaction for each session. `AccessContext(user_id: str, account_id: str | None, role: Role | None, staff: StaffRole | None, mfa: bool)`.
- Produces: `async record(session, ctx, action: str, target: str, before: dict | None, after: dict | None, reason: str | None = None) -> int`; `async verify_chain(session) -> ChainResult(ok: bool, first_bad_id: int | None)`
- Produces: roles `pl_owner` (migrations) and `pl_app` (application, `NOBYPASSRLS`, owns no table). Schema `core`.
- Tables: `account_settings(account_id text pk, status, approved_at, daily_export_limit int null, plan text default 'free')`, `saved_views(id uuid, account_id, owner_id, name, filters jsonb, columns jsonb, version int, created_at, updated_at)`, `audit_log(id bigint, at, actor_id, staff_role, action, target, before, after, reason, prev_hash bytea, hash bytea)`

- [ ] **Step 1: Write failing tests** against real PostgreSQL as `pl_app`:
  - Account A cannot select, update, delete or insert a row of account B in `saved_views`.
  - After a session for account A closes, a session on the same connection with `account_id=None` sees 0 rows. The test uses a pool size of 1.
  - Every table in `core` that has an `account_id` column has row security enabled and forced. The test reads `pg_class`, so a new table without a policy fails.
  - `UPDATE` and `DELETE` on `audit_log` fail for `pl_app` and also for `pl_owner`.
  - 20 concurrent `record` calls make one valid chain. After a superuser changes one row with triggers off, `verify_chain` returns that ID.
  - If the business transaction rolls back, its audit row does not exist.
  - `alembic upgrade head`, `downgrade base`, `upgrade head` works on an empty database.
- [ ] **Step 2: Run** and see them fail.
- [ ] **Step 3: Implement.** Set `app.account_id` and `app.staff` with `set_config(..., true)` in each transaction. Policies compare with `nullif(current_setting('app.account_id', true), '')`. `record` takes `pg_advisory_xact_lock` before it reads the previous hash. The hash is SHA-256 of the previous hash and the canonical JSON of the row.
- [ ] **Step 4: Routes** `GET/POST /v1/views`, `PATCH/DELETE /v1/views/{id}`. The name has 1 to 80 characters. An account can have 200 views. The routes use the dependency `auth.current`. In this task it always returns 401, and the tests override it. Task 3 replaces it. `PATCH` needs `version` and returns 409 `version_conflict` if it is old.
- [ ] **Step 5: Run** `make test-core lint-core`. Expected: PASS. **Commit** `add isolated accounts and audit log`

### Task 3: Service token

**Files:** Create `auth.py`, `tests/test_auth.py`; modify `app.py`

**Interfaces:**
- Produces: `current(request) -> AccessContext`, `require_account(*roles: Role)`, `require_staff(*roles: StaffRole)` as FastAPI dependencies.
- `Role = owner | admin | member | billing`. `StaffRole = superadmin | support | operations | finance | compliance`.
- Token: JWT, `EdDSA` only, `iss=prooflead-web`, `aud=prooflead-core`, claims `sub`, `acc`, `role`, `staff`, `mfa`, `iat`, `exp`, `jti`. Lifetime 60 seconds maximum. Clock tolerance 5 seconds.

- [ ] **Step 1: Write failing tests:** a valid token passes. Each of these returns 401 `unauthorized`: no token, `alg=none`, HS256 signed with the public key text, wrong issuer, wrong audience, expired, lifetime of 10 minutes, unknown role. `require_staff("superadmin")` returns 403 `mfa_required` when `mfa=false` and 403 `forbidden` for role `support`. All routes except `/health/*` and `/v1/brand/public*` return 401 without a token; the test walks `app.routes`.
- [ ] **Step 2: Run** and see them fail. **Step 3: Implement** with PyJWT. **Step 4: Run.** Expected: PASS. **Step 5: Commit** `add service token checks`

### Task 4: Field registry

**Files:** Create `fields/{models,service,routes,seed}.py`, a migration, `tests/{test_fields,test_field_seed}.py`

**Interfaces:**
- Produces: table `field_defs(id uuid, key, label, entity person|company, type, group_name, synonyms text[], position int, status active|archived|purged, storage column|attributes, filterable, sortable, visible, exportable, personal_data bool, min_plan text null, version int, archived_at)`
- `FieldType = text | keyword | keyword_list | integer | decimal | boolean | date | url | email | phone`
- `FieldService`: `list(entity=None, status="active")`, `create(FieldCreate)`, `update(id, FieldUpdate, version)`, `archive(id, version, reason)`, `restore(id, version)`, `reorder(entity, ids: list[UUID])`, `coerce(field, raw: object) -> CoerceResult(value, error)`
- Routes: `GET /v1/fields` for all users (visible and active only); `/v1/admin/fields` for `superadmin` and `operations`.

- [ ] **Step 1: Write failing tests:**
  - The seed creates every field in spec section 5.1, runs two times without duplicates, and does not overwrite a label that staff changed.
  - The key matches `^[a-z][a-z0-9_]{1,47}$`. A key cannot be used again after archive. `key`, `entity`, `type` and `storage` cannot change; a request to change them returns 422.
  - Limits: field 501 and filterable field 201 return 422 `field_limit`. Two concurrent creates at 499 make only one field.
  - `email` and `phone` types cannot be filterable or sortable, and `personal_data` is always true for them.
  - An archived field is not in `GET /v1/fields`. Restore works for 30 days. After that it returns 409 `restore_expired`.
  - An old `version` returns 409 `version_conflict`, and the stored row does not change.
  - `coerce`: integer accepts `"1,200"` and rejects `"1.5"`; date accepts `2026-12-24` and rejects `12/05/2026` as ambiguous; boolean accepts yes/no/true/false/1/0; url rejects `javascript:`; keyword_list splits on `;` and `,`, trims, and removes duplicates; text removes control and zero-width characters.
  - Each change makes exactly one audit row.
- [ ] **Step 2: Run** and see them fail. **Step 3: Implement.** **Step 4: Run.** Expected: PASS. **Step 5: Commit** `add flexible field registry`

### Task 5: Credit rates

**Files:** Create `rates/{models,service,routes}.py`, a migration, `tests/test_rates.py`

**Interfaces:**
- Produces: `RateCard` with integer fields and start values: `email_record=1`, `mobile_phone=5`, `other_phone=2`, `companies_per_credit=5`, `repeat_free_months=12`, `bounce_days=14`, `free_plan_credits=25`, `approval_over_records=25`, `daily_export_limit=10000`, `rollover_months=1`, `pack_expiry_months=12`, `grace_days=3`, and `plans: dict[str, PartialRateCard]`
- Produces: append-only table `rate_versions(id, starts_at, card jsonb, created_by, reason, created_at)`; `active(session, at: datetime | None = None) -> RateVersion`; `quote(card, plan: str, emails: int, mobiles: int, other_phones: int, companies: int) -> int`
- Routes: `GET /v1/rates` (all users), `GET/POST /v1/admin/rates`, `POST /v1/admin/rates/preview`, `DELETE /v1/admin/rates/{id}` for a version that has not started. Roles `superadmin` and `finance`.

- [ ] **Step 1: Write failing tests:**
  - `quote(default, "free", 100, 10, 5, 0) == 160`. `quote(default, "free", 0, 0, 0, 6) == 2`. All zeros give 0.
  - A plan value replaces the default value for only that plan.
  - A version with a start time one hour ahead: `active(now)` is old, `active(now + 2h)` is new.
  - A start time in the past returns 422. `starts_at=null` means now, from the database clock.
  - Negative values, decimals, values over 100000 and `companies_per_credit=0` return 422.
  - A reason of 5 or more characters is necessary. `UPDATE` on `rate_versions` fails. A started version cannot be deleted (409 `already_started`).
  - Property test with Hypothesis: a quote is never negative, and it never decreases when a count increases.
- [ ] **Step 2: Run** and see them fail. **Step 3: Implement.** Company credits round up. **Step 4: Run.** Expected: PASS. **Step 5: Commit** `add credit rate versions`

### Task 6: Brand

**Files:** Create `brand/{models,service,routes,images}.py`, a migration, `tests/{test_brand,test_images}.py`

**Interfaces:**
- Produces: `brand_versions(id, status draft|published|archived, version int, product_name, logo_dark_key, logo_light_key, favicon_key, accent, accent_ink, support_email, sender_name, sender_email, terms_url, privacy_url, custom_domain, published_at)`. A partial unique index allows one published row and one draft row.
- Produces: `clean_logo(data: bytes) -> CleanImage(data: bytes, content_type: str, extension: str)`; `contrast(a: str, b: str) -> float`
- Routes: `GET /v1/brand/public`, `GET /v1/brand/public/assets/{key}` (no token); `/v1/admin/brand` GET, PUT draft, POST `/assets`, POST `/publish`, POST `/{id}/restore`. Role `superadmin`.

- [ ] **Step 1: Write failing tests:**
  - The first public brand is `product_name="ProofLead"`, `accent="#ff8d6b"`, `accent_ink="#331005"`.
  - An SVG with `<script>`, `onload`, `<foreignObject>`, `javascript:` links, an external `href`, CSS `url(http...)`, `<!ENTITY>` or `<animate>` either loses those parts or is rejected. The output parses and contains none of them. A normal SVG with paths and local gradients stays usable.
  - A PNG with extra bytes at the end is encoded again without them. A file with a PNG name and HTML content is rejected. More than 512 KB returns 413. An image over 4096 pixels on one side is rejected before full decode.
  - A contrast under 4.5 between `accent` and `accent_ink` returns 422.
  - `terms_url` must be `https`. `custom_domain` must be a host name without a scheme or path. A line break in `sender_name` returns 422.
  - Publish changes the public response. Restore makes a new published version from an old one.
  - An old draft `version` returns 409.
  - Assets have `content-security-policy: default-src 'none'; style-src 'unsafe-inline'`, `x-content-type-options: nosniff` and a content-hash key. A key with `../` returns 404.
- [ ] **Step 2: Run** and see them fail. **Step 3: Implement** with Pillow for raster files, `defusedxml` and an allow-list of elements and attributes for SVG. **Step 4: Run.** Expected: PASS. **Step 5: Commit** `add white label brand`

### Task 7: Web app, login, teams and core proxy

**Files:** Create `apps/web/` from `https://github.com/boxyhq/saas-starter-kit` at the commit in `apps/web/UPSTREAM.md`; create `lib/core/{token,client,origin}.ts`, `pages/api/core/[...path].ts`, tests; modify `compose.yaml`, `Makefile`, CI

**Interfaces:**
- Produces: `mintCoreToken(input: {userId: string; accountId: string | null; role: TeamRole | null; staff: StaffRole | null; mfa: boolean}): Promise<string>`; `coreFetch<T>(req, path: string, init?): Promise<T>`; browser path `/api/core/*` with the header `x-account-id`
- The team ID is the core `account_id`.

- [ ] **Step 1: Copy** the kit without its Git history. Keep its LICENSE. Write `UPSTREAM.md` with the repository, commit and changes. Update dependencies until `npm audit --omit=dev` shows no high or critical finding. If one cannot be fixed, record it in `UPSTREAM.md`.
- [ ] **Step 2: Remove** the parts we do not use: Svix, Retraced, Sentry defaults, sample pages and all languages except English. Login, sign-up, email confirmation, password reset, teams, invitations, roles, API keys and SSO must still work. Add the role `BILLING`.
- [ ] **Step 3: Write failing tests:**
  - A user in team A who sends `x-account-id` for team B gets 403, and the core service gets no request.
  - A user who was removed from a team gets 403 on the next request.
  - `POST`, `PATCH`, `PUT` and `DELETE` without a same-site `Origin` get 403.
  - The proxy drops `cookie`, `authorization` and all `x-forwarded-*` headers from the browser. It never returns the core token.
  - A path with `..`, `//` or an encoded slash gets 400.
  - If the core service is down, the response is 502 with code `core_unavailable`, in less than 10 seconds.
  - A token from `mintCoreToken` passes the Python check. The test runs against the real core service.
- [ ] **Step 4: Implement** with `jose`. The private key comes from the server environment only.
- [ ] **Step 5: Browser test** (Playwright): sign up, confirm the email through the local mail server, create a team, invite a member, sign out, sign in.
- [ ] **Step 6: Run** `make up test-web lint-web`. Expected: PASS. **Commit** `add web app with login and teams`

### Task 8: Staff access with two-factor login

**Files:** Create `lib/staff/{totp,guard}.ts`, a Prisma migration, `scripts/staff-grant.ts`, `pages/admin/security.tsx`, `pages/api/staff/*`, tests

**Interfaces:**
- Produces: Prisma `StaffMember(userId unique, role, totpSecretEnc, totpConfirmedAt, lastStep int, recoveryHashes, disabledAt)`; `requireStaff(req, res, ...roles): Promise<StaffSession>`; command `npm run staff:grant -- <email> <role>`

- [ ] **Step 1: Write failing tests:**
  - A normal user gets 404 for every `/admin` page and `/api/staff` route.
  - Staff without a second factor can open only `/admin/security`.
  - A code works one time only. A second use of the same code fails. The time window is one step on each side.
  - Five wrong codes in 15 minutes lock the check for 15 minutes.
  - A recovery code works one time. The database has only hashes.
  - The second-factor session ends after 12 hours, at sign-out, and when `disabledAt` is set.
  - The last active superadmin cannot be disabled or changed to a lower role, also with two concurrent requests.
  - The TOTP secret in the database is encrypted with AES-256-GCM and a key from the environment.
- [ ] **Step 2: Run** and see them fail. **Step 3: Implement.** **Step 4: Run.** Expected: PASS. **Step 5: Commit** `add staff access with second factor`

### Task 9: Design system and app shell

**Files:** Create `components/ui/*` (shadcn/ui), `components/shell/{AppShell,AdminShell,BrandProvider}.tsx`, `styles/tokens.css`; modify all kept BoxyHQ pages

**Interfaces:**
- Produces: `<AppShell>`, `<AdminShell>`, `useBrand()`, `<DataTable columns rows loading empty error onSort />`, `<ConfirmDialog reasonRequired />`, `<PageState kind="loading|empty|error" />`
- Tokens from the Query option in `docs/design/ui-options.html`: `--bg #181311`, `--p1 #201a17`, `--p2 #2b2320`, `--ln #3b312c`, `--ink #f5eeea`, `--mut #b5a79f`, `--no #f3a6c4`, font Hanken Grotesk (self-hosted). `--ac` and `--on` come from the brand.

- [ ] **Step 1: Write failing tests:** axe finds no serious or critical issue on sign-in, sign-up, team settings and the empty app page. No page scrolls sideways at 360 px. A brand change shows the new name, logo, accent and favicon after one reload. A script opens each customer page and email, and searches the visible text for "verified", "verify", "verification" and "BoxyHQ" and finds none in customer pages and emails.
- [ ] **Step 2: Implement.** Replace react-daisyui on every kept page. All controls work with the keyboard and have a visible focus. Motion stops with `prefers-reduced-motion`.
- [ ] **Step 3: Run** tests and take screenshots at 1440 px and 390 px. **Step 4: Commit** `add dark design system`

### Task 10: Superadmin screens

**Files:** Create `pages/admin/{index,fields,rates,brand,audit}.tsx`, `components/admin/*`, core route `GET /v1/admin/audit`, tests

**Interfaces:**
- Consumes: routes from Tasks 4, 5 and 6; `<AdminShell>`, `<DataTable>`, `<ConfirmDialog>`

- [ ] **Step 1: Write failing browser tests:**
  - **Fields:** staff add the field `funding_round` and see it in the list; edit its label; reorder with the mouse and with the keyboard; archive it with a reason; restore it. A 409 shows "Someone changed this field. Reload to see the new version." and keeps the typed text.
  - **Rates:** staff change the mobile rate from 5 to 6, see an example cost for 1,000 records before the save, enter a reason and save. The history shows both versions and who made them. A future start time shows "Starts on <date>".
  - **Brand:** staff change the name, colours and logo, see a live preview, then publish. The sign-in page shows the new brand. Restore brings back ProofLead.
  - **Audit:** staff filter by person, action and date, and see before and after values. The page shows if the audit chain is complete.
  - A `support` user sees no Fields, Rates or Brand page, and the API returns 403.
- [ ] **Step 2: Implement.** `GET /v1/admin/audit` uses a cursor and returns 50 rows.
- [ ] **Step 3: Run** `make test`. Expected: PASS. Take screenshots. **Step 4: Commit** `add superadmin screens`
