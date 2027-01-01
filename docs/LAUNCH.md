# Launch list

This list has the launch gates of section 20 of `mvp1.txt`. Each line has its evidence or its open point. The date of this state is 2027-01-01.

The states are:

- **Done:** a test or a document proves it.
- **Part:** the software is ready, but a step in the real world is open.
- **Open:** a person must do it.

**The project is not ready for a public launch.** The legal work, the accuracy test and the real accounts are open.

## Legal

| Gate | State | Evidence or next step |
|---|---|---|
| A privacy lawyer reviewed the source memo, the terms of sale and the privacy notice | Open | Order the review for India and the United States. |
| The data broker registration is complete | Open | Ask the lawyer about California and the other states. |
| The DROP account works in the sandbox | Open | The software has no connection to DROP. The lawyer must confirm the present process first. |
| A contact point for privacy requests in India is public | Part | The site has an opt-out page. You must publish a name and an address. |
| Closed markets stay closed | Done | `test_gates.py`, `test_suppression_replay.py` |

## Data

| Gate | State | Evidence or next step |
|---|---|---|
| The accuracy test with 1,000 records | Open | Load real records, and check them with a real email service. |
| The confidence bands | Open | The accuracy test must come first. |
| The rule for records of unknown source | Done | Staff see "Source: not classified". A market gate can close a source class. |

## Product

| Gate | State | Evidence or next step |
|---|---|---|
| INV-1: a suppressed person never goes out | Done | `test_suppression.py`, `test_delivery.py`, `test_api.py` |
| INV-2: the balance is the sum of the ledger | Done | `test_credits.py` |
| INV-3: each credit has one delivered record | Done | `test_delivery.py`, `test_exports.py` |
| INV-4: each delivery has one receipt | Done | `test_exports.py` |
| INV-5: a closed market never goes out | Done | `test_gates.py` |
| INV-6: each date has a source | Done | `test_email_check.py`, `test_load.py`. The product shows a neutral status with the date of the check or of the file. |
| INV-7: a refund is never larger than the price | Done | `test_credits.py`, `test_bounces.py`, `test_payments.py` |
| INV-8: the search has only active records | Done | `test_index_check.py` |
| The same tests in a staging installation | Open | There is no staging installation. |
| An export continues after a crash | Done | `test_exports.py` stops the export at each place. |
| The rules against refund abuse | Done | `test_bounces.py` |
| A receipt for each delivery | Done | `test_exports.py` |

## Security and operation

| Gate | State | Evidence or next step |
|---|---|---|
| An external penetration test | Open | Order it after the staging installation. `test_route_roles.py` is not a replacement. |
| A restore with the newest suppression lists | Part | `make check-production` does this on one server. The test in the cloud is open. |
| Persons on call, instructions and a status page | Open | `docs/DEPLOY.md` has the instructions. Name the persons, and select a status page. |
| Budgets for the data providers | Part | `test_signals.py`. There is no contract with a provider. |
| The load test | Open | Run `deploy/load/search.js` against the staging installation. |

## Commercial

| Gate | State | Evidence or next step |
|---|---|---|
| Razorpay and Stripe with real purchases and refunds | Open | The tests use stubs. Set the test keys first, and then the live keys. |
| The GST and the tax invoices | Open | Ask a tax adviser. The software makes receipts and no tax invoices. |
| Ten design partners and a support channel | Open | |

## Licences

- Reacher needs a commercial licence for this use. Without it, the status of each email check is Unknown.

## Known gaps

- The alert for a new address of an API key is on the API Keys page and in the audit log. The app sends no email for it.
- There are no canary records that show a copy of the data. They need domains and phone numbers that you control.
- Nobody tested the sign-in of claude.ai and ChatGPT with OAuth, because they need a public server.
- The Helm chart and the Terraform files did not run in a real cloud.
