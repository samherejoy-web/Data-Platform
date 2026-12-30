# Handoff

Updated: 2026-12-29

## Goal

Build ProofLead, a B2B contact and company data platform for India and the US. It must hold more than 100 million records.

## Current state

- The user approved the design: `docs/superpowers/specs/2026-12-24-prooflead-design.md`. Section 13 has the release order. The launch point is release 7.
- Releases 1 to 5 are complete and merged into `release-1-base`. They are ready for the review of the user. Nobody deployed them.
- `make check-production` passed on 2026-12-28 at `294fa2d`, with real images, HTTPS, import, search, closed markets, backup and restore. The merge has the same code.
- All test groups of releases 1 to 5 passed, but not in one run. Each group that failed ran again after its correction.
- Release 3 answers in 395 ms (p95) with 200,000 people and 5 searches at a time.
- An import now shows how many rows have people without a country that we can read. The market gate hides these people.
- The code on `r6` corrects the minor findings of releases 3 and 5 (Tasks 24 and 25), and has the search screen of Task 23.
- A members browser test failed one time on 2026-12-28 and then passed. High load is a probable cause, but it is not proved.
- The code of releases 6 and 7 is on the branch `r6`, which contains `r6-intelligence`, `r6-list-audit` and `release-1-base`. It is on GitHub at `928bda5`. It is not merged.
- On 2026-12-29 all 581 jest tests, types and lint passed on the code of `928bda5`. Core group 2 passed (1,284 tests). Core group 1 (1,283 tests), the build and the browser tests still ran at this update. `make check-production` did not run.
- `928bda5` corrects the single sign-on findings M6, M8, M9 and M11 (Task 22). It adds the migration `20261229010000_directory_user_id`.
- If a person gets a new email in the directory, the person keeps the old account. Single sign-on with the new email is refused.
- `docs/LAUNCH.md` on `r6` has the launch gates. It says that the project is not ready for a public launch.
- The AWS and Azure files in `deploy/` on `r6` never ran in a real cloud.
- A test with 100 million records did not run.
- The worktrees are in `/tmp/claude-1000/prooflead-wt/`. A stop of the codespace removes them. Then run `git worktree prune`, and make them again from the branches.
- `autosave.sh loop` in the ledger folder saves uncommitted worktree files in `refs/autosave/BRANCH` every 2 minutes. Start it after each restart.
- This codespace has an idle timeout of 30 minutes (checked on 2026-12-28). The user setting of 200 minutes changes only new codespaces.
- The production files are for one server: `compose.production.yaml`, `deploy/Caddyfile` and `scripts/`. The guide is `docs/DEPLOY.md`.
- The first CI run on `r6` (52281527279) had four failed jobs. `fad4070` corrects them. Read the result of run 52425680913 before you merge.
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

- `core-shards.sh` runs no test when a test name has special characters. Split the core tests by file, and read the exit code of pytest.
- Uncommitted corrections of 2026-12-28 were lost in a restart. Commit early.

## Known limits

- `pillow` 13.0.0 has CVE-2026-137940 and no corrected version. The app does not use the faulty part. The CI has an exception. Remove it when a new version is available.
- `npm audit` shows 16 moderate findings and no high finding.
- `storage.py` has the fixed S3 region `us-east-1` (Task 21).
- Single sign-on: the browser test of the new question page has no result yet (Task 22).
- The file `a.py` is not in Git, and its owner is not known. Ask the user before you remove it.

## Next steps

1. Read the results of core group 1, the browser tests and CI run 52425680913 on `r6`.
2. Run `make check-production` on `r6`. If all checks pass, merge it into `release-1-base` (Tasks 20 to 25).
3. Ask the user to select a private test server. The user decided on 2026-12-28 to test after the whole codebase is complete.
4. Push the branches again after each merge. Scan new commits for secrets first.
5. Ask the user for: header rows from real source files, prices and GST data, and a server with a domain and a mail server.
