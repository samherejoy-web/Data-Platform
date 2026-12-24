# Handoff

Updated: 2026-12-24

## Goal

Build ProofLead, a B2B contact and company data platform for India and the US. It must hold more than 100 million records.

## Current state

- The user approved the design: `docs/superpowers/specs/2026-12-24-prooflead-design.md`. Section 14 has the user decisions.
- The plan for release 1 is `docs/superpowers/plans/2026-12-24-release-1-base.md`. It has 10 tasks.
- Work is on the branch `release-1-base`. Sub-agents build one task at a time, and a different agent reviews each task.
- The progress ledger is `.superpowers/sdd/2026-12-24-release-1-base/progress.md`. Git does not track it. Read it before you start a task.

## Decisions from the user

- The interface is the Query option, dark, with LinkedIn links, company logos and email provider icons.
- Support AWS and Azure. The user has not selected one.
- The superadmin changes credit rates, columns and the brand in the panel.
- Signals, GCC view, list audit, public API and MCP are in the launch.
- Companies have an indexed hierarchy.
- Do not say that data is verified, in any place that a customer can see.
- The user adds provider keys during testing. There is no commercial Reacher licence yet.

## Failed attempts

- Open SaaS does not fit, because it needs the Wasp framework.

## Next steps

1. Complete the 10 tasks of release 1.
2. Get header rows from different source files. Release 2 (import) needs them.
3. Write the plan for release 2.
