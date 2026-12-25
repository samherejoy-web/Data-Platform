# ProofLead design

Status: approved by the user with the changes in section 14. Date: 2026-12-24.

Inputs: `mvp1.txt` (v1.0) and `mvp.txt` (v1.1). Edge-case IDs in this document refer to those files. This document wins where it is different. Section 12 lists each difference.

## 1. Goal

ProofLead lets a customer find a small, exact group of business contacts in India and the US. The customer filters more than 100 million records, blocks their own lists, and exports the result with credits. A superadmin controls the full platform from one panel.

Success means these things:

- An operator can load any Access or CSV file without a code change.
- An operator can add or remove a data column without a code change.
- A filter change shows a new count and first page in less than 800 ms at p95 with 100 million records.
- No account can see the data, lists or exports of a different account.
- Credits always reconcile with the ledger.

Not in scope: email sending, sequences, CRM sync, LinkedIn page collection, and sales in the EU or UK.

## 2. Approaches

| Approach | Trade-off | Decision |
|---|---|---|
| A. Lean modular app | Few services. Temporal and Neo4j come later. | Used for data, search and all other features |
| B. Full v1.1 stack | Complete, but it has more cost and more failure points | Not used |
| C. Open-source SaaS starter | Login and billing are ready. We must adapt the structure. | Used for login, teams and billing |

The starter is **BoxyHQ SaaS Starter Kit** (Apache-2.0). It is a Next.js application with teams, roles, invitations, API keys, SSO, audit events and Stripe. Open SaaS is also good, but it uses the Wasp framework. Wasp controls the full application structure, so it does not combine well with approach A.

BoxyHQ does not have Razorpay, a credit ledger, a superadmin panel or GST invoices. We build those. Its last commit was in May 2026 and it uses NextAuth 4 and React 18. We copy it once, update its dependencies, and then own the code.

## 3. Architecture

```
Browser ── Next.js web (BoxyHQ base: login, teams, billing, UI, superadmin)
                 │ signed service token: user, account, role
API clients ─ FastAPI core (search, export, suppression, import, fields, signals)
                 │
   ┌─────────────┼──────────────┬───────────────┐
PostgreSQL 16  OpenSearch     Valkey        Object storage (S3 API)
truth, ledger, search copy    cache, rate   uploads, Parquet, exports
queue          (rebuildable)  limits
                 │
Python workers (Procrastinate queue in PostgreSQL)
import │ index │ export │ email check │ suppression │ signals
                 │
Access reader (Java, Jackcess) │ Reacher (separate service) │ Providers │ Groq
```

| Part | Choice | Reason |
|---|---|---|
| Web | Next.js, shadcn/ui, TanStack Table and Virtual | Good base for dense tables. MIT licences. |
| Core and workers | Python, FastAPI, Polars, DuckDB | v1.0 selects FastAPI. Python has the best tools for messy files. |
| Queue | Procrastinate | It uses PostgreSQL, so a job and its data commit together. |
| Search | OpenSearch | Facets, exclusions and synonyms on 100 million documents. Apache-2.0. |
| Cache | Valkey | Same protocol as Redis. BSD licence. |
| Access files | Jackcess | Reads `.mdb` and `.accdb` from Access 97 to 2019 on Linux. Apache-2.0. |
| Phone rules | `phonenumbers` | Python version of Google libphonenumber. Apache-2.0. |

Workflow code sits behind an interface, so Temporal can replace the queue later. The company hierarchy uses PostgreSQL recursive queries first. Neo4j is added only if the v1.1 benchmark gate fails.

## 4. Import: CSV, Excel, Access and SQL Server

One Access file cannot be larger than 2 GB. Thus 100 million records are in many files, and the import must work in batches of files.

### 4.1 Four ways to load data

1. **Browser upload.** Multipart upload to object storage. It continues after a network failure.
2. **Bucket folder.** An operator copies files to a private bucket. The superadmin starts a batch import.
3. **Direct Access pull.** A small command-line connector runs on the machine that has the Access files. It reads the tables with Jackcess and sends compressed parts to the bucket. It does not need Microsoft Access.

4. **Direct SQL Server pull.** The same connector reads SQL Server through the Microsoft JDBC driver. Check its licence and its supported versions in release 2.
   - The operator uses a login that can only read. The connector sends only `SELECT` statements.
   - The password stays on that machine. ProofLead never receives or stores it.
   - The operator selects tables or views. The connector reads large tables in key ranges, so a restart continues.
   - A `.bak` or `.mdf` file needs a SQL Server to open it. Restore it there first, or export it to CSV.

All four ways use the same mapping screen, the same rules and the same dry run.

Supported formats: `.accdb`, `.mdb`, `.csv`, `.tsv`, `.txt`, `.xlsx`, `.parquet`, and `.zip` or `.gz` files that contain them.

### 4.2 Mapping

1. **Profile.** The system reads a sample. For each column it finds the type, the fill rate, the number of different values and examples.
2. **Suggest.** It scores each possible field from the header name, saved synonyms and value patterns. For example, a value with `linkedin.com/in/` is a person profile URL, even if the header is `F7`.
3. **Confirm.** The operator sees each source column, sample values, the suggested field and the score. The operator can accept, change, ignore, split, join, or create a new field.
4. **Save.** The mapping becomes a template. Its key is a fingerprint of the headers. The next file with the same headers maps automatically.
5. **Dry run.** The system processes 10,000 rows. It shows accepted, merged and rejected counts before the full run.

Mapping is one to one:

- One source column goes to one field. One field takes its value from one source column.
- If a second column selects the same field, the screen shows both columns and refuses the second one.
- The operator can select a split or a join on purpose. For example, a full name splits into two fields. The screen marks it.
- The operator cannot start the import while a conflict is open. The server does the same check.
- Many standard fields have common header names. A test makes sure that each name leads to one field only.
- A second list holds unclear names, such as `Phone`, `DND`, `City` and `Turnover`. This list wins over all scores. The operator must select the field, also when the score is high.
- A saved template keeps that choice for files with the same headers.

Rules:

- A score of 90 or more is accepted in advance, but the operator still confirms a new template.
- A score below 90 needs a decision. An unmapped column never blocks the import. It stays in the raw Parquet copy, so a later mapping can recover it without a new upload.
- Transforms are a fixed list: trim, split name, join, date format, number format, country default, value lookup and constant. Users cannot enter code.
- Groq can suggest a field for a strange header. It receives the header and the value shapes only, not real values.

### 4.3 Duplicates

Match keys, from strong to weak:

| Key | Action |
|---|---|
| Same normalised work email | Merge |
| Same canonical LinkedIn person URL | Merge |
| Same phone (not shared) and same normalised name | Merge |
| Same normalised name, company domain and city | Merge |
| Same name and company, but a different city or title | Keep separate, add to the review list |

- A `record_keys` table holds one row for each key hash. A unique constraint finds duplicates inside one file and across all files.
- Role addresses such as `info@` and shared phones are never merge keys.
- If keys point to two records, the system merges them. If a strong key disagrees, it adds the pair to the review list.
- Each field has its own winner rule. Default: newest source date, then highest source priority, then longest valid value. List fields join their values.
- An operator can undo a merge or a full import batch. Each value keeps its batch ID.

### 4.4 Speed

Files become typed Parquet parts. Workers clean the parts in parallel. PostgreSQL loads them with `COPY` to unlogged staging tables, then merges them by hash partition. Search indexing starts after the merge, with refresh off. Each part has a checkpoint, so a restart continues and does not repeat.

Counts must reconcile for each batch: rows read = created + merged + rejected + quarantined.

## 5. Flexible columns

A **field registry** controls every column. Each field has a key, label, entity (person or company), type, group, synonyms, order and status. It also has these switches: filterable, sortable, visible, exportable, personal data and plan access.

- About 55 common fields are real PostgreSQL columns. All other fields are in one `attributes` JSONB column with type checks from the registry.
- **Add:** The superadmin creates a field. It appears in mapping, filters, tables, exports and the API. OpenSearch accepts a new mapped field without a full reindex. Only records with a value need an update.
- **Rename:** Only the label changes. The key is permanent.
- **Remove:** The field becomes archived and disappears from all screens at once. The superadmin can restore it for 30 days. Then a job deletes the values.
- **Change type:** The system builds a new field version, reports values that do not convert, and then changes over.
- Limits: 500 fields, of which 200 are filterable. This prevents a mapping explosion (IX-E07).
- A field that a saved search uses shows a warning before removal.

### 5.1 Starting fields

The registry starts with 100 fields for a contact and 100 for a company. That is the maximum that the user set. Staff can add more fields, up to the limits above.

We compared the list with the public field lists of Apollo, ZoomInfo and People Data Labs, and with the public filter pages of Sales Navigator and Cognism. CRM activity fields are not included, because ProofLead does not send email. Birth date, sex, salary and home address are not included, although some products have them. They are sensitive and do not help a business search.

| Group | Contact fields |
|---|---|
| Person (15) | first name, middle name, last name, full name, honorific, title, normalised title, seniority, department, sub-department, person LinkedIn URL, other profile URLs, languages, years of experience, time in role |
| Title hierarchy (10) | seniority rank, management level, job function, job specialty, secondary titles, reports to (title), buying role, manages people, founder, board member |
| Career (10) | headline, employment status, role start date, company start date, time in company, previous title, previous company, previous seniority, past titles, past companies |
| Background (6) | skills, certifications, schools, degrees, fields of study, LinkedIn connections |
| Person location (7) | city, state, country, postal code, time zone, world region, metro area |
| Email (18) | primary, secondary and third email, and for each: status, catch-all, role account, free domain, last checked date |
| Phone (22) | mobile, work direct, home, other, and for each: E.164 number, extension, line type, format status, shared number. Mobile and work direct also have a do not call flag |
| Person signals (5) | signal types, latest signal date, job change date, promotion date, left the company |
| System (7) | source class, source name, import batch, collected date, created date, updated date, data score |

| Group | Company fields |
|---|---|
| Company (21) | name, legal name, alternate names, website, domain, alternate domains, company LinkedIn URL, Facebook URL, X URL, Instagram URL, YouTube URL, Crunchbase URL, logo URL, description, founded year, company phone, company email, operating status, stock ticker, stock exchange, company rankings |
| Company location (9) | street, city, state, country, postal code, number of locations, world region, metro area, operating countries |
| Company size (12) | employees, employee range, size segment, revenue, revenue range, revenue currency, headcount growth, headcount growth in two years, revenue growth, employees by department, average employee tenure, employee turnover rate |
| Classification (13) | industry group, industry, sub-industry, secondary industries, niche tags, keywords, SIC, NAICS, NIC, company type, business models, products and services, competitors |
| Technology (6) | technologies, technology categories, email provider, email gateway, cloud providers, CRM system |
| Funding (7) | latest stage, latest amount, latest date, total funding, funding rounds, investors, funding currency |
| Structure (10) | parent company, parent domain, ultimate parent, ultimate parent domain, relation to parent, hierarchy level, number of subsidiaries, GCC unit, GCC city, GCC functions |
| India (5) | CIN, GST state, registration date, paid-up capital, MSME category |
| Signals (10) | signal types, latest signal date, open jobs, job titles in demand, job locations, hiring departments, leadership change date, expansion date, acquisition date, layoff date |
| System (7) | the same as for a contact |

### 5.2 Title hierarchy

A raw title always stays as the source wrote it. The taxonomy of release 2 fills these levels from it:

title -> normalised title -> job specialty -> sub-department -> department -> job function

Seniority is a separate line. A lower rank number is more senior, so a sort by rank shows the decision makers first.

| Rank | Seniority | Management level | Examples |
|---|---|---|---|
| 1 | Owner, Founder | Executive | Founder, Proprietor, Managing Partner |
| 2 | C-level | Executive | CEO, CFO, CTO, Managing Director (India) |
| 3 | VP | Executive | President of a unit, SVP, VP, AVP |
| 4 | Head | Senior management | Head of Sales, Country Head |
| 5 | Director | Senior management | Director, General Manager (India) |
| 6 | Manager | Management | Senior Manager, Manager, Deputy Manager |
| 7 | Senior | Individual contributor | Senior Engineer, Lead, Principal |
| 8 | Entry | Individual contributor | Engineer, Executive (India), Associate |
| 9 | Intern | Individual contributor | Intern, Trainee, Apprentice |
| 10 | Unknown | Unknown | Empty or unclear title |

- The same title can have a different rank in India and in the US. `Executive` is junior in India. The country and the company size can change the rank.
- `Director` in India can be a legal board position. The board member field shows that separately.
- Staff can change this table in the Taxonomy area.

## 6. Search and filters

- **Logic:** values in one field use OR. Different fields use AND. List fields have "match any" and "match all". Every value can be excluded. An advanced mode has nested AND/OR groups up to three levels.
- **Operators:** is, is not, contains, exact phrase, starts with, is known, is unknown, between, before and after. A user can paste up to 10,000 values, such as domains or titles.
- **Niche:** industry, then niche tag, then free keyword. Each keyword search can look in the title, company name, description, tags or technologies. The result shows which field matched.
- **Live counts:** each filter value shows its count. Counts are exact to 10,000, then rounded. A user can request an exact count.
- **Table:** choose, reorder, resize and pin columns. Sort, compact rows, 25/50/100 rows, saved views and keyboard control.
- **Paging:** the interface shows page numbers. The server uses a cursor and a point in time, so rows do not move between pages. A user can open the first 10,000 results. They must refine the filters or export to go further.
- **Contact values:** the table shows masked values. The full value appears after a reveal or export that uses credits.
- **Suppression:** it applies before counting, before paging and again at delivery.
- **Plain language:** Groq changes a sentence into filters. The user sees and edits the filters before the search uses them. If Groq is not available, a rules parser does the work.

### 6.1 Interface

The user selected the **Query** option: a sentence box, editable filter tokens and a full-width table.

- The name cell has a LinkedIn icon that opens the person URL. The company cell has the logo, the website link and a LinkedIn icon.
- The server never opens a LinkedIn page. The link is a stored value.
- The superadmin can upload a company logo. If the data has a logo URL, a worker copies the image through the safe URL checks, resizes it and stores it. Without a logo, the cell shows the first letters of the company name.
- The email cell shows a provider icon only after we check the address. A tooltip shows the provider name, the status and the last checked date.
- The provider comes from the MX records of the domain: Google Workspace, Microsoft 365, Zoho, Yahoo, Proton, Rediffmail Pro, Amazon WorkMail, security gateways (Proofpoint, Mimecast, Barracuda), other, or none. A gateway can hide the real provider, so the tooltip shows the gateway name.
- The MX result is stored for each domain for 30 days. Email provider is also a filter and an export field. The field belongs to the company and uses the company domain, not the domain of a personal address.

## 7. Accounts, plans and credits

The user approved these starting values. The superadmin can change every value in this table from the panel, without a deployment. A change makes a new price version with a start time. An export keeps the price that the user confirmed. The panel shows an example cost before the change is saved.

| Item | Rule |
|---|---|
| Email record | 1 credit |
| Phone added to a record | 5 credits for a mobile, 2 for other lines |
| Company-only record | 1 credit for 5 companies |
| Same record again | Free for 12 months for the same account |
| Undeliverable email | Skipped and not charged |
| Unknown or catch-all email | Not included unless the user selects it. Then the normal price applies. |
| Hard bounce | Credit returned if reported in 14 days, with the v1.0 abuse limits |
| Free plan | 25 credits, no phone numbers |
| Credit expiry | Monthly credits continue for one more month. Purchased packs last 12 months. |
| Failed renewal | 3 days of grace, then the free plan |
| New account | Can search at once. The superadmin approves it before the first export of more than 25 records. |
| Daily export limit | Set for each plan. Default 10,000 records. |

- India accounts pay in INR with Razorpay. US accounts pay in USD with Stripe. The billing country selects the provider, and a wallet has one currency.
- An export reserves credits, charges for delivered records and releases the rest. It cannot make a balance negative.
- Roles: owner, admin, member, billing. The owner can limit credits for each member.

## 8. Email and phone checks

- **Email:** Your Reacher service checks an address at export if the last check is older than 30 days. The rate is limited for each mail domain. Results are Deliverable, Risky, Undeliverable and Unknown.
- **Phone:** `phonenumbers` tests the format, country and possible line type. No open-source tool can tell if a number is active. That needs a paid network lookup. US numbers often return "fixed line or mobile", and the interface shows that text. A paid adapter can be added later.
- **Words:** The product never says that data is "verified". It uses "Email status", "Last checked" and "Updated". A test searches all interface text, exports and emails for the word. The v1.0 "Proof Card" becomes "Record details".

Reacher states that its open-source licence is AGPL-3.0, and that closed projects need a commercial licence. We call it as a separate service. You must confirm which licence you have.

## 9. Superadmin panel

| Area | Controls |
|---|---|
| Overview | Revenue, active accounts, exports, search speed, errors, provider cost |
| Customers | Approve, suspend, change plan, adjust credits, set limits, view as customer for a limited time |
| Data | Imports, mapping templates, review list, undo batch, record editor |
| Fields | Add, edit, archive, reorder, set plan access |
| Branding | Product name, logos for light and dark areas, favicon, colours, support address, email sender, legal links, custom domain |
| Taxonomy | Titles, seniority, departments, industries, niche tags, synonyms |
| Suppression | Global list, removal requests, source block |
| Plans | Prices, credit rates for each field and plan, packs, coupons, limits, price history, invoices |
| Providers | Keys, budgets, order, health, stop switch |
| AI | Model, prompt version, token limit, test results |
| System | Jobs, retry, feature flags, market gates, index rebuild, cache clear |
| Staff | Roles: superadmin, support, operations, finance, compliance |
| Audit | Search and export of every staff action |

Two-factor login is necessary for all staff. A credit change of more than 10,000 and a global suppression removal need a second person. If there is only one superadmin, a 24-hour delay replaces the second person.

### 9.1 White label

The brand is data and not code. The interface, emails, receipts, exports and MCP server read one brand record. The superadmin sees a preview, then publishes it. An earlier version can be restored. Uploaded logos must be PNG, JPEG, WebP or SVG. The server cleans SVG files and checks colour contrast. The first brand is ProofLead.

### 9.2 Organisation hierarchy

- `companies` has `parent_id`, `ultimate_parent_id`, relation type (subsidiary, branch, brand, GCC unit), source, confidence, and valid-from and valid-to dates.
- `company_closure` holds one row for each ancestor and descendant pair, with the depth. A query for all units of a group is one index lookup, with no recursion.
- Import maps companies in this order: registry ID, domain, LinkedIn company URL, then normalised name with country. A weak match goes to the review list.
- A change that makes a cycle is rejected. The maximum depth is 10.
- Both tables use hash partitions. The search index stores the ultimate parent and all ancestor IDs, so "include subsidiaries" is a fast filter.
- The interface shows a tree. A user can select one unit, a branch or the full group. An operator can move, merge or split a company, with undo.
- Customers can save a segment. A segment is a stored filter that updates automatically, or a fixed list of record IDs.

## 10. Security

- PostgreSQL row-level security separates accounts. The application database role cannot turn it off.
- Email and phone values use envelope encryption with a cloud key service. Search and matching use keyed hashes.
- Personal data does not appear in logs, caches, AI prompts or the search index.
- The web app has a strict content security policy, secure cookies, CSRF protection and rate limits.
- Uploads are parsed in a separate container with no network access and with memory limits.
- Exports escape spreadsheet formulas.
- CI runs secret, dependency, container and code scans.
- User-supplied URLs pass the source registry and private-address checks.

No team can promise zero defects. The evidence is the test set in section 11.

## 11. Scale, deployment and tests

- **Local:** Docker Compose with all services and synthetic data.
- **Production:** Kubernetes with one Helm chart for AWS and Azure. Each cloud has its own values file and Terraform module. The application uses only common interfaces: PostgreSQL, OpenSearch, Redis protocol and an object storage port with S3 and Azure Blob adapters.
- AWS can use its managed OpenSearch service. On Azure, the OpenSearch Kubernetes operator runs the cluster.
- PostgreSQL uses 64 hash partitions. OpenSearch uses shards of 30 to 50 GB, one replica and blue/green index changes.
- Web, API and each worker type scale separately. Backups have point-in-time recovery, with a tested restore.
- This codespace has 2 CPU cores, 7 GB of memory and 12 GB of free disk. It cannot hold 100 million records. We test with 1 million here and with 100 million synthetic records in the cloud before launch.

Tests: unit, property, integration with real services, account isolation, INV-1 to INV-14, crash and resume, browser, accessibility, load and restore.

## 12. Differences from v1.0 and v1.1

| Specification | Change | Reason |
|---|---|---|
| Promise of verified data | Neutral status and dates | Your instruction |
| Access and CSV only | SQL Server is a source too. Mapping is one to one. | Your instruction |
| Partition by country | Partition by hash | Two markets give very unequal partitions |
| No in-place mapping change | New fields can be added in place | Flexible columns need it |
| Temporal | PostgreSQL queue behind an interface | Fewer services |
| Commercial email and phone vendors | Reacher and `phonenumbers` | Your instruction |
| UNKNOWN_LEGACY warning label | Neutral "Source: not classified", visible to staff | Your instruction |

Opt-out handling, global suppression and market gates stay, because they are product functions in your specification.

## 13. Release order

1. **Base:** repository, local stack, BoxyHQ base, account isolation, field registry, design system.
2. **Data:** CSV, Excel, Access and SQL Server import, one-to-one mapping, cleaning, duplicates, undo.
3. **Search:** index, all filters, table, saved views, plain-language search.
4. **Money:** ledger, plans, Stripe, Razorpay, exports, receipts, email and phone checks, bounce credits.
5. **Control:** superadmin panel, account and global suppression, market gates, audit.
6. **Intelligence:** provider adapters, hiring and funding signals, GCC view, list audit, public API and MCP server.
7. **Scale:** cloud setup, 100 million record test, security test, restore test. **Launch point.**

Each release has an architect plan, a build by sub-agents, a separate review and an optimisation pass. A release is complete only when its tests pass.

## 14. User decisions

| # | Decision | Answer |
|---|---|---|
| D1 | Interface | Query, with LinkedIn links, logos and email provider icons |
| D2 | Cloud | Not selected. Support AWS and Azure. |
| D3 | Credit rules | Approved. The superadmin can change all rates in the panel. |
| D4 | Signals, GCC view, list audit, API and MCP | In the launch |
| D5 | Merge rule and organisations | Approved, with an indexed company hierarchy |
| D6 | Commercial Reacher licence | Not yet. The check service stays replaceable. |
| D8 | Standard fields | At most 100 for a contact and 100 for a company, from the market leaders |
| D9 | Import | One-to-one mapping for CSV, Access and SQL Server |
| D7 | Name and brand | ProofLead for now. The superadmin can change the brand. |
