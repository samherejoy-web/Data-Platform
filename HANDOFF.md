# Handoff

Updated: 2026-12-28

## Goal

Build ProofLead, a B2B contact and company data platform for India and the US. It must hold more than 100 million records.

## Current state

- The user approved the design: `docs/superpowers/specs/2026-12-24-prooflead-design.md`. Section 13 has the release order. The launch point is release 7.
- Release 1 (base) is complete and merged into the local branch `release-1-base`. Nobody deployed it.
- Release 2 (import) is built on `r2-data`, and release 3 (search) on `r3-search`. Their gates passed. Release 3 answers in 395 ms (p95) with 200,000 people and 5 searches at a time.
- Release 4 (money) is built. `r4-fix` has the corrections of its 15 review findings.
- Release 5 (control) is built. The branch `r5-fix` contains releases 2 to 5. It corrects the critical finding and the 3 important findings of `r5-review-1.md`. Minors 2, 3, 4 and 7 to 11 are open.
- The full core and web gates run on `r5-fix` at `d3db565` since 2026-12-28. Their results are not known yet.
- Release 6 (intelligence) is in work on `r6-intelligence` (company tree) and `r6-list-audit` (list audit). Their tests did not run to the end. The query `_CHANGES` in `companies/tree.py` was too slow. The last commit has an untested correction.
- Release 7 has a plan and no code.
- Plans for releases 5, 6 and 7 are on the branch `r5-control`.
- None of releases 2 to 5 is merged into `release-1-base`. Merge only `r5-fix`, because it contains the others. A test merge had no conflict.
- The worktrees are in `/tmp/claude-1000/prooflead-wt/`. A stop of the codespace removes them. Then run `git worktree prune`, and make them again from the branches.
- `autosave.sh loop` in the ledger folder saves uncommitted worktree files in `refs/autosave/BRANCH` every 2 minutes. Start it after each restart.
- This codespace still has an idle timeout of 30 minutes (checked on 2026-12-28). The user setting of 200 minutes changes only new codespaces. To use it, make a new codespace from the pushed branches.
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
- Support AWS and Azure. The user selects one later.
- The superadmin changes credit rates, columns and the brand in the panel.
- Signals, GCC view, list audit, public API and MCP are in the launch.
- Companies have an indexed hierarchy.
- Import has one-to-one mapping, and the sources are CSV, Excel, Access and SQL Server. It is in release 2. `ASK_FIRST` in `fields/header_names.py` lists the headers that need a question.
- Do not say that data is verified, in any place that a customer can see.
- Use as many parallel sub-agents as possible, but keep memory and disk safe. The rules are in `parallel-rules.md` in the ledger folder.
- Complete releases 1 to 5 first for the review of the user. Then build releases 6 and 7.
- The GitHub repository stays public. On 2026-12-28 the user told us to push all branches to it.
- GCC view: show each Indian unit with a parent in a different country, with a size filter. Mark IT service companies, so that a customer can hide them.
- A person export without contact values costs 1 credit.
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

1. Read the gate results of `r5-fix` in `/tmp/claude-1000/prooflead-wt/cache/`. If they are lost, run `core-gate.sh` and `web-gate.sh` again. Correct each failure.
2. Run `make check-production` in the worktree. Then merge `r5-fix` into `release-1-base`, and set tasks 15 to 19 to `done`.
3. Tell the user that releases 1 to 5 are ready for review.
4. Merge `r5-fix` into the `r6-` branches. Correct the tree query, and complete releases 6 and 7 (Tasks 20 and 21).
5. Push the branches again after each merge. Scan new commits for secrets first.
6. Ask the user for: header rows from real source files, prices and GST data, and a server with a domain and a mail server.
