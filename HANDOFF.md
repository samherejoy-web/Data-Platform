# Handoff

Updated: 2026-12-28

## Goal

Build ProofLead, a B2B contact and company data platform for India and the US. It must hold more than 100 million records.

## Current state

- The user approved the design: `docs/superpowers/specs/2026-12-24-prooflead-design.md`. Section 13 has the release order. The launch point is release 7.
- Releases 1 to 5 are complete and merged into `release-1-base`. They are ready for the review of the user. Nobody deployed them.
- `make check-production` passed on 2026-12-28 at `294fa2d`, with real images, HTTPS, import, search, closed markets, backup and restore. The merge has the same code.
- All test groups of releases 1 to 5 passed, but not in one run. Each group that failed ran again after its correction.
- Release 3 answers in 395 ms (p95) with 200,000 people and 5 searches at a time.
- An import now shows how many rows have people without a country that we can read. The market gate hides these people.
- Open minor findings of release 5: 2, 3, 4, 7 to 11 in `r5-review-1.md` (Task 25).
- A members browser test failed one time on 2026-12-28 and then passed. High load is a probable cause, but it is not proved.
- Release 6 (intelligence) is in work on `r6-intelligence` (company tree) and `r6-list-audit` (list audit). Their tests did not run to the end. The query `_CHANGES` in `companies/tree.py` was too slow. The last commit has an untested correction.
- Release 7 has a plan and no code.
- The worktrees are in `/tmp/claude-1000/prooflead-wt/`. A stop of the codespace removes them. Then run `git worktree prune`, and make them again from the branches.
- `autosave.sh loop` in the ledger folder saves uncommitted worktree files in `refs/autosave/BRANCH` every 2 minutes. Start it after each restart.
- This codespace has an idle timeout of 30 minutes (checked on 2026-12-28). The user setting of 200 minutes changes only new codespaces.
- The production files are for one server: `compose.production.yaml`, `deploy/Caddyfile` and `scripts/`. The guide is `docs/DEPLOY.md`.
- The CI has a new job, `production-check`. It did not run on GitHub yet.
- The mail client now needs TLS when `SMTP_USER` is set. No test used a real external mail server.
- No independent agent reviewed the production files.
- The progress ledger is `.superpowers/sdd/2026-12-24-release-1-base/progress.md`. Git does not track it. `web-gate.sh` and `core-test.sh` in that folder run the checks in groups.
- Before the tests, run `docker start prooflead-storage-1 prooflead-web-mail`, `test-db.sh` and `test-search.sh`. Without them, many tests fail.
- An image build needs about 3 GB of the main disk. Build one image at a time, and run `docker builder prune -af` after each. `slot.sh` stops with less than 2 GB free.
- The local app uses the tested images with the tag `0.1.0`. A copy of the old local database and `.env` is in `~/prooflead-local-backup-2026-12-28`.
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
- The production check failed when its people had no country, because the market gate hid them. Test people need a country.
- The first production check failed. The core container could not read the migrations, because the host had strict file modes. The Dockerfile now sets the owner.

## Known limits

- `pillow` 13.0.0 has CVE-2026-137940 and no corrected version. The app does not use the faulty part. The CI has an exception. Remove it when a new version is available.
- `npm audit` shows 16 moderate findings and no high finding.
- `storage.py` has the fixed S3 region `us-east-1` (Task 21).
- Correct the open single sign-on items before single sign-on is on (Task 22).
- The file `a.py` is not in Git, and its owner is not known. Ask the user before you remove it.

## Next steps

1. Get the review of releases 1 to 5 from the user.
2. Merge `release-1-base` into the `r6-` branches. Correct the tree query, and complete releases 6 and 7 (Tasks 20 and 21).
3. Correct the open minor findings of release 5 (Task 25).
4. Push the branches again after each merge. Scan new commits for secrets first.
5. Ask the user for: header rows from real source files, prices and GST data, and a server with a domain and a mail server.
