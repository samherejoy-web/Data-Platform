# Release 7 (Scale and launch) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The product runs in one cloud with 100 million records, survives the loss of a machine, and passes the launch list.

**Architecture:** One Helm chart for AWS and Azure. Terraform makes the cluster, the database, the storage and the keys. The application knows only PostgreSQL, OpenSearch, the Redis protocol, a storage port and a key port.

**Tech Stack:** Helm, Terraform (or OpenTofu), k6 (AGPL-3.0, only as a tool), the stack of releases 1 to 6.

**Spec:** `docs/superpowers/specs/2026-12-24-prooflead-design.md`, sections 3, 4.4, 10 and 11. The launch list is in `mvp1.txt`, section 20.

## Global Constraints

- All constraints of the plans for releases 1 to 6 stay.
- No step makes a cloud resource without the approval of the user, because each one costs money. Each step shows an estimate of the cost first.
- No secret is in the repository, in a Terraform state without encryption, or in a container image.
- The test with 100 million records uses synthetic data only.
- The single-server setup of `docs/DEPLOY.md` stays in use for small installations.

## Decisions

- **First the parts that need no cloud:** Tasks 1 to 3 run in this codespace. Tasks 4 to 6 need the decision of the user for AWS or Azure.
- **Storage and keys** have two adapters each: S3 and Azure Blob, AWS KMS and Azure Key Vault. The present key ring stays for one server.
- **Load speed:** the present load takes one lock for each group of 1,000 rows. A large first import uses a different path: staging tables, one partition at a time, and then the keys.

## Review Focus

1. A bulk load stops at partition 40 of 64: a new start continues, and no record comes two times (Task 1).
2. A key service that does not answer: no contact value is lost, and the search still works with masks (Task 2).
3. A restore of a backup from yesterday: all newer opt-outs work before the site opens (Task 5).
4. A new version starts while an export runs: the export completes, and it charges one time (Task 4).

---

### Task 1: Bulk load and index speed

- [ ] Write failing tests for Review Focus 1. The bulk path and the normal path give the same records for the same file.
- [ ] Measure 1 million rows in this codespace if the disk has 15 GB free, else 200,000. Record rows for each second, the memory and the size on disk.
- [ ] Calculate the size and the time for 100 million records from these numbers. Write the result in `docs/SCALE.md` with its assumptions.
- [ ] Set the number of OpenSearch shards from the size. A shard has 30 to 50 GB.

### Task 2: Storage and key adapters

- [ ] Write failing tests with the same test set for each adapter. Use SeaweedFS and Azurite.
- [ ] Implement `AzureStorage`, a region setting for `S3Storage`, and `KeyService` with a local, an AWS and an Azure form.
- [ ] Change the data key without a stop of the service. A job seals all old values again and reports its progress.

### Task 3: Security test and load test

- [ ] Run a security review of all routes with two accounts and each role. Write a test for each route: no token, wrong account, wrong role.
- [ ] Run the secret, dependency, container and code scans. Correct each high finding.
- [ ] Write k6 scripts for the search, the reveal and the export. The target is a p95 of 800 ms for the search.

### Task 4: Helm chart

- [ ] Write the chart with values for AWS and Azure. Test it with `kind` if the memory is sufficient, else in the CI.
- [ ] Each service has limits, probes, a disruption budget, no root user and a network policy. The file reader has no network access.
- [ ] Test Review Focus 4 with a rolling update.

### Task 5: Cloud setup and restore

- [ ] Write the Terraform module for the selected cloud. Show the plan and the cost to the user, and wait for the approval.
- [ ] Set up point-in-time recovery, alerts, and a restore in an empty environment. Test Review Focus 3 and record the time.

### Task 6: The 100 million record test

- [ ] Load 100 million synthetic people and 10 million companies. Record the time, the cost and the size.
- [ ] Run the load scripts with 200 users. Correct each part that misses its target, and run the test again.
- [ ] Remove the test environment after the user agrees.

### Task 7: Launch list

- [ ] Go through section 20 of `mvp1.txt`. For each line, write the evidence or the open point in `docs/LAUNCH.md`.
- [ ] A new reviewer reads the final state. Correct critical and important findings.

## What only the user can do

- Select AWS or Azure, and approve the cost.
- Give a domain, a mail service, and the live keys of Stripe, Razorpay, Groq, Reacher and the data providers.
- Get the legal review for India and the United States, and the answer about the data broker registration.
- Get an adviser for GST and tax invoices.
- Order an external penetration test.
