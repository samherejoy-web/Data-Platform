# Handoff

Updated: 2026-12-26

## Goal

Build ProofLead, a B2B contact and company data platform for India and the US. It must hold more than 100 million records.

## Current state

- The user approved the design: `docs/superpowers/specs/2026-12-24-prooflead-design.md`. Section 13 has the release order. The launch point is release 7.
- Release 1 (base) is complete and merged into the local branch `release-1-base`. Nobody pushed or deployed it.
- Release 2 (import) is built on the branch `r2-data`. Its core tests and `make check-production` passed. It is not merged yet.
- Release 3 (search) is built on the branch `r3-search`, which contains release 2. Two reviews found faults. The core corrections are merged into `r3-search`. The web corrections are on `r3-web-fix`, and are not merged yet. Run the full gates after the merge.
- Release 4 (money) is in work, from `docs/superpowers/plans/2026-12-26-release-4-money.md`. The branches are `r4-money` (ledger and plans), `r4-checks` (email and phone checks), `r4-delivery` (reveal) and `r4-payments` (Stripe and Razorpay).
- The plans for releases 5 and 6 are on the branch `r5-control`. Release 7 has no plan.
- The worktrees are in `/tmp/claude-1000/prooflead-wt/`. A restart removes them. Then make them again from the branches.
- The production files are for one server: `compose.production.yaml`, `deploy/Caddyfile` and `scripts/`. The guide is `docs/DEPLOY.md`.
- Checks on 2026-12-26: 915 core tests, 510 Jest tests and 120 browser tests passed. The web tests ran at `79cef14`, before the mail change.
- After the mail change, the mail tests, types, lint and format passed. `make check-production` also passed with the real images, HTTPS, backup and restore.
- The CI has a new job, `production-check`. It did not run on GitHub yet.
- The mail client now needs TLS when `SMTP_USER` is set. No test used a real external mail server.
- No independent agent reviewed the production files.
- The progress ledger is `.superpowers/sdd/2026-12-24-release-1-base/progress.md`. Git does not track it. `web-gate.sh` and `core-test.sh` in that folder run the checks in groups.
- To start the local test services, run `docker start prooflead-postgres-1 prooflead-valkey-1 prooflead-storage-1 prooflead-web-mail`.
- A web image build needs about 2 GB of the main disk. Remove the build cache after it.
- An old `.env` needs `make secrets` for the new keys.

## Decisions from the user

- The interface is the Query option, dark, with LinkedIn links, company logos and email provider icons.
- Support AWS and Azure. The user has not selected one.
- The superadmin changes credit rates, columns and the brand in the panel.
- Signals, GCC view, list audit, public API and MCP are in the launch.
- Companies have an indexed hierarchy.
- Import has one-to-one mapping, and the sources are CSV, Excel, Access and SQL Server. It is in release 2. `ASK_FIRST` in `fields/header_names.py` lists the headers that need a question.
- Do not say that data is verified, in any place that a customer can see.
- Use as many parallel sub-agents as possible, but keep memory and disk safe. The rules are in `parallel-rules.md` in the ledger folder.
- The user adds provider keys during testing. There is no commercial Reacher licence yet.

## Failed attempts

- Open SaaS does not fit, because it needs the Wasp framework.
- The first production check failed. The core container could not read the migrations, because the host had strict file modes. The Dockerfile now sets the owner.

## Known limits

- `pillow` 13.0.0 has CVE-2026-137940 and no corrected version. The app does not use the faulty part. The CI has an exception. Remove it when a new version is available.
- `npm audit` shows 16 moderate findings and no high finding.
- `storage.py` has the fixed S3 region `us-east-1` (Task 21).
- Correct the open single sign-on items before single sign-on is on (Task 22).
- The file `a.py` is not in Git, and its owner is not known. Ask the user before you remove it.

## Next steps

1. Correct the findings of the release 3 reviews, and run `web-gate.sh` and `core-gate.sh` again.
2. Measure the search with synthetic records (plan of release 3, Task 6). Then merge `r3-search` into `release-1-base`.
3. Build release 4 from `docs/superpowers/plans/2026-12-26-release-4-money.md`. Then plan and build releases 5 to 7 (Tasks 19 to 21).
4. Ask the user for: header rows from real source files, prices and GST data, and a server with a domain and a mail server.
