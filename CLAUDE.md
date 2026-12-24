# Data-Platform: instructions for Claude

## Language

- Write and think in ASD-STE100 Simplified Technical English only. This rule applies to replies, plans, documents, code comments, commit messages and handoffs.
- Write a maximum of 20 words in an instruction sentence. Write a maximum of 25 words in a descriptive sentence.
- Use the active voice, simple tenses, and one instruction in each sentence.
- Use one word for one meaning. Put the condition before the command.
- Do not change code, identifiers, commands, quoted text or error messages.
- Keep uncertainty in the text. Do not remove a doubt to make a sentence short.
- For a document or a long text, use the `asd-ste100` skill. Then run its linter:
  `python3 "$(ls ~/.claude/plugins/cache/asd-ste100-skill/asd-ste100/*/scripts/ste-lint.py | tail -1)" FILE`
- If the user writes in a different language or asks for a different style, obey the user.

## Start of a session

1. Read `HANDOFF.md`.
2. Run `task-master list`, then `task-master next`.
3. If you need earlier decisions, use the claude-mem `mem-search` skill.

## Skill selection

Use the smallest set of skills that does the task. Load a skill only when the task needs it.

| Task | Use first | Use only if necessary |
|---|---|---|
| New feature or unclear request | superpowers `brainstorming`, `writing-plans` | |
| Write code | superpowers `test-driven-development` | |
| Bug or failed test | superpowers `systematic-debugging` | `debug-issue` |
| Find code or examine structure | code-review-graph MCP tools | `Grep`, `Read` |
| Review a change | `review-changes` | superpowers `requesting-code-review` |
| Track tasks | Task Master | |
| Find past work | claude-mem `mem-search` | |
| New UI: style, colors, fonts | `ui-ux-pro-max` | `frontend-design` |
| Improve or audit a UI | `impeccable` | `web-design-guidelines` |
| React or Next.js code | `vercel-react-best-practices` | `vercel-composition-patterns` |
| Explore a website | `agent-browser` | |
| Repeatable browser tests | `playwright-cli` | |
| Word, Excel, PowerPoint or PDF files | `docx`, `xlsx`, `pptx`, `pdf` | |
| Make a new skill | `skill-creator` | superpowers `writing-skills` |

- Do not use two skills for the same step.
- Before you use agent-browser, run `agent-browser skills get core`.
- For Task Master commands, read `.taskmaster/CLAUDE.md`. Do not import that file here, because it is long.
- Use Task Master as the only permanent task list. Keep superpowers plans for the steps of one task.
- Do not deploy, push, or start a cloud sync unless the user tells you to.

## End of each successful run

A run is successful when the requested work is complete and its checks pass. Do these steps before the final reply. If the run changed no files and made no decisions, ignore them.

1. **Graph:** Run `code-review-graph update`. If the user wants the visual graph, run `code-review-graph visualize`.
2. **Review:** If code changed, run `code-review-graph detect-changes --brief`. Correct the problems that it shows, or report them.
3. **Task list:** Run `task-master set-status --id=ID --status=done` for completed tasks. Add tasks for new work.
4. **Memory:** The claude-mem hooks record the session automatically. Do not copy the session into memory files. Save only a permanent decision or a user preference in the Claude Code memory.
5. **Handoff:** Update `HANDOFF.md` with the current state, failed attempts, decisions and next steps. Replace old data. Do not make a log.
6. In the final reply, tell the user which of these items you updated. If a step failed, show the error.

If the run failed, do not set the task to `done`. Record the failure and its cause in `HANDOFF.md`.

## Tool setup

If a tool is missing, read `docs/AGENT-SETUP.md`.
