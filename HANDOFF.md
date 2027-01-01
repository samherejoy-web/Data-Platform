# Handoff

Updated: 2027-01-01

## Goal

Build ProofLead, a B2B contact and company data platform for India and the US. It must hold more than 100 million records.

## Current state

- The user approved the design: `docs/superpowers/specs/2026-12-24-prooflead-design.md`. Section 13 has the release order. The launch point is release 7.
- Releases 1 to 6 are complete and merged into `release-1-base`. No external server has them.
- The code of release 7 is also merged: the Helm chart, the Terraform files, the key service and `docs/LAUNCH.md`. The cloud files never ran in a real cloud.
- CI run 52662850506 passed all 12 jobs at `97013e9` on 2026-12-30. This is the merged code. Only this handoff and the task list are newer.
- The code is ready for a private test server. It is not ready for a public launch. `docs/LAUNCH.md` has the open gates.
- On 2026-12-30 the public API and the MCP server gave error 502 in the production setup, because the proxy could not find `core`. `581e0c5` corrects it, and the production check now calls both.
- `.env.production.example` had wrong names for the Stripe keys. An `.env.production` from before `581e0c5` needs the names that start with `PL_`.
- Release 3 answers in 395 ms (p95) with 200,000 people and 5 searches at a time. A test with 100 million records did not run.
- If a person gets a new email in the directory, the person keeps the old account. Single sign-on with the new email is refused.
- The production files are for one server: `compose.production.yaml`, `deploy/Caddyfile` and `scripts/`. The guide is `docs/DEPLOY.md`.
- The mail client needs TLS when `SMTP_USER` is set. No test used a real external mail server.
- No independent agent reviewed the production files. The controller examined them on 2026-12-30.
- The test copy of the code is the worktree `/tmp/claude-1000/prooflead-wt/check`. A stop of the codespace removes it. Then run `git worktree prune`.
- `autosave.sh loop` in the ledger folder saves uncommitted worktree files in `refs/autosave/BRANCH` every 2 minutes. Start it after each restart.
- This codespace has an idle timeout of 30 minutes (checked on 2026-12-28).
- The progress ledger is `.superpowers/sdd/2026-12-24-release-1-base/progress.md`. Git does not track it. `browser-test.sh NAME WEB_PORT CORE_PORT FILES` runs browser tests in the worktree. `web-gate.sh` and `core-test.sh` in that folder run the checks in groups.
- Before the tests, run `docker start prooflead-storage-1 prooflead-web-mail`, `test-db.sh` and `test-search.sh`. Without them, many tests fail.
- An image build needs about 3 GB of the main disk. Build one image at a time, and run `docker builder prune -af` after each.
- The full app runs in this codespace with synthetic data, on the private forwarded port 3000. To start it after a restart, run `docker compose --profile search up -d`.
- On 2026-12-31 at 07:40 UTC the stack started again after a restart, and all 78 checks passed. The images contain the two corrections of the demo.
- For about 2 minutes after a start, the worker writes `SearchDown` errors. They stop when OpenSearch is ready.
- `node scripts/demo/demo.mjs` has the commands `seed`, `accounts`, `code NAME` and `check`. The secrets of the demo are in `.demo/`, and Git ignores that folder.
- The demo has 13 accounts, 307 companies and 3,432 people. All domains end with `.example`. `check` signs in as each account.
- The GitHub proxy changes our `Origin` to `http://localhost:3000`, and the app then refused each sign-in. `compose.codespace.yaml` adds a Caddy proxy that restores it. `COMPOSE_FILE` in `.env` starts it.
- On 2026-12-31 a browser test through the GitHub address found more defects. All of them are corrected, with tests:
  - A file of exported people had no company values. `exports/run.py` read them from the person. Files from before the correction stay empty.
  - The sign-in page ignored the link that the person opened, and showed the internal address `0.0.0.0`.
  - The staff pages had no sign-out.
  - The label "Global centre" was cut in the search table. A phone does not show this label.
  - The public API and the MCP server gave error 404 at the GitHub address.
  - After a team rename, the page showed the old name until a reload.
- All core tests passed on 2026-12-31. Two files reached a time limit under load, and passed alone. The web gate passed with 171 browser tests, before the last changes to the label and the rename.
- The filters are above the results, in columns, and a button closes them. They are not in popups (`FilterPanel.tsx`). A click on a value starts the search immediately, and more than one filter can be open. Groups also open in the page (`GroupEditor.tsx`).
- On 2026-12-31 a browser script tested each field and condition in the new panel: 178 fields for people and 85 for companies. All 1,130 counts agreed with the database. The demo has no values for 95 of the 178 fields.
- The API Keys page shows the MCP address and copy-ready examples (`ConnectAssistant.tsx`). `stack-check.mjs` now also uses two MCP tools. The full production check passed with them in CI.
- All 39 unit suites and all browser groups passed with the filter panel and the MCP examples.
- On 2026-12-31 at 14:38 UTC the demo search server `prooflead-opensearch-1` got a stop signal. The cause is not known. `docker start prooflead-opensearch-1` corrects it.
- On 2026-12-31 paid calls through MCP, the page and an export agreed with the credit ledger of each account. This included retries, parallel calls, limits and one refund.
- MCP takes a key, or a sign-in with OAuth. The code is in `api/oauth.py`, migration `0028`, `pages/connect.tsx` and `lib/core/connections.ts`. Task 26 is done.
- On 2027-01-01 these checks passed on this code before its commit: 608 unit tests, all browser and design groups, 96 related core tests, lint and types. The demo runs the new images, and `demo.mjs check` passed. The full core tests passed on 2026-12-31. CI run 53098149876 passed all 12 jobs at `0350729` on 2027-01-01, with the full production check.
- On 2027-01-01 a review of the OAuth code found two defects. Both are corrected, with tests in `test_oauth.py`:
  - The limit of open sign-ins counted for each assistant. One visitor could block all persons who use the same assistant. It now counts for each network address.
  - The errors of the MCP library are frozen dataclasses. Do not raise them in an `async with` block of a session. An assistant then gets a server error and not the correct error.
- The API Keys page shows an alert for 7 days when a key has a new network address. The audit log has `api_key.new_address`. We keep only a keyed hash (migration `0029`). The demo runs this code. Connections have no alert, because the servers of an assistant change their addresses. The app sends no email for it.
- Directory sync had a defect, which is corrected. If the core service was down, a removed admin kept the access, and the directory got "success". Now the directory gets error 502, and it can send the change again. `dsync.spec.ts` tests this.
- On 2026-12-31 the real Claude Code signed in with OAuth on this computer, connected, and lost its access after the removal. Nobody tested claude.ai and ChatGPT, because they need a public server.
- A removal of an owner or an admin, and the removal of a team, now need the core service. If it does not answer, the app shows an error and changes nothing.
- An assistant with its own address type, such as `cursor://`, cannot use OAuth. It must use a key.
- The MCP server works with the official client and with Claude Code. The new tool `list_fields` gives the fields and operators. Before, an assistant guessed the field names.
- On 2026-12-31 a browser script used most functions of the customer pages and the staff pages on the live app, with clicks and the keyboard. It reversed its changes. One request to remove a test entry from the suppression list waits, and test imports stay in the list.
- `demo.mjs check` sends its own `Origin` to `localhost`, so it cannot find a fault in the GitHub path.
- `APP_URL` in `.env` is the address of this codespace. Sign-in fails from a different address. Change it for a new codespace.
- A copy of the old local database and `.env` is in `~/prooflead-local-backup-2026-12-28`.
- `0bc436f` corrects two defects. Company names had no width next to the label "Global centre". The billing page ignored a plan that staff gave.
- The browser test in `companies.spec.ts` has a new line for the company name. This test did not run on 2026-12-31. The payment tests ran and passed.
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

- After a normal sign-in, a customer comes to the search page (decided on 2026-12-31).
- MCP must have OAuth before the launch. The user approved the design on 2026-12-31. The design is `docs/superpowers/specs/2026-12-31-mcp-oauth-design.md`, and the task is number 26.
- The user has a server, a domain and a mail server. Their details are not known yet (2026-12-31).
- Keep `a.py` out of each commit.
- The data source is the repository `Amitsjoysm/310m-refresh-platform`, branch `feat/p1-p3-vertical-slice` (told on 2026-12-31). The user wants to know how to host it, and how to pull its data automatically.
- Filters must not open in popups. They are in the page, and it must be easy to select many (decided on 2026-12-31).

## Failed attempts

- Open SaaS does not fit, because it needs the Wasp framework.
- The production check failed when its people had no country, because the market gate hid them. Test people need a country.
- The first production check failed. The core container could not read the migrations, because the host had strict file modes. The Dockerfile now sets the owner.

- The local production check failed on 2026-12-30, because the disk was 92% full. OpenSearch refuses a new index above 90%. The check now stops early. Use CI for it, or free some disk first.
- `core-shards.sh` runs no test when a test name has special characters. Split the core tests by file, and read the exit code of pytest.
- After a restart, the folder `/tmp/claude-1000/prooflead-wt/locks` is gone, and `slot.sh` then waits forever. Docker can make the parent folder again as root. Correct the owner, and make `locks` and `cache`.
- Uncommitted corrections of 2026-12-28 were lost in a restart. Commit early.

- Two OpenSearch servers and a web build together need more memory than this codespace has. `slot.sh` then stops with "no room". Stop `prooflead-test-search` before a build.
- With the demo search server and the test search server on at the same time, the test browser crashes ("Target crashed"). Stop `prooflead-opensearch-1` for these tests, and start it after them.
- The browser tests need `PL_TEST_OPENSEARCH_URL=http://127.0.0.1:9201` for the test search server.
- Run `search.spec.ts` and `companies.spec.ts` apart. In one run they share a database, and the counts are wrong.

- `check-locale.js` finds only literal keys. Write `x ? t('a') : t('b')`, not `t(x ? 'a' : 'b')`.
- The account `samherejoy-web` gets error 404 for the data source repository (tried again on 2027-01-01). Nobody examined its code.
- In a new worktree, run `uv sync --locked --all-extras`. Without it, the tests do not find `azure`.

## Known limits

- `pillow` 13.0.0 has CVE-2026-137940 and no corrected version. The app does not use the faulty part. The CI has an exception. Remove it when a new version is available.
- `npm audit` shows 16 moderate findings and no high finding.
- Single sign-on: no test used a real identity provider.
- The staff panel has no link in the customer menu. Staff must open `/admin`.
- The demo shows no payments and no revenue, because there are no payment keys.
- The file `a.py` is not in Git, and its owner is not known. Ask the user before you remove it.

## Next steps

0. Read the CI result of the commit with the OAuth corrections and the address alert (migration `0029`). Before it, CI passed at `0350729`.
1. Get a private test server, a domain and a mail server from the user. Then follow `docs/DEPLOY.md`.
2. Ask the user for: header rows from real source files, prices, GST data and payment test keys.
3. On a larger server, run the load test and the test with 100 million records (Task 21).
4. Go through the open gates of `docs/LAUNCH.md`. The legal review and the penetration test need external persons.
5. Scan new commits for secrets before each push.
6. Ask the user for domains and phone numbers for canary records. Without them, this part of `mvp1.txt` (section 16.5) stays open.
7. When the user gives access to the data source repository, examine it. Then design the hosting and the automatic import. In our import, a person must still do the mapping steps.
