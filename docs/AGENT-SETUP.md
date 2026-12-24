# Agent tool setup

The repository keeps the plugin list, the MCP servers and the copied skills. A new machine or a rebuilt codespace does not have the global tools. Run these commands to install them:

```bash
pipx install code-review-graph
npm install -g agent-browser task-master-ai @playwright/cli
agent-browser install --with-deps
playwright-cli install-browser chromium
npx claude-mem install --setup browser
npx claude-mem telemetry disable
code-review-graph build
```

Then start Claude Code again. Accept the plugins and the MCP servers when Claude Code asks.

| Source | Where it is | Scope |
|---|---|---|
| superpowers, anthropics/skills, claude-mem, ui-ux-pro-max, impeccable, agent-browser, Task Master, asd-ste100 | `.claude/settings.json` | Project plugins |
| vercel-labs/agent-skills | `.claude/skills/`, `skills-lock.json` | Project files |
| playwright-cli, code-review-graph skills | `.claude/skills/` | Project files |
| code-review-graph, Task Master servers | `.mcp.json` | Project MCP |

Task Master uses the `claude-code` provider, so it does not need an API key. Its AI commands use your Claude plan.
