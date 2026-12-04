# agypo

A skills-only engineering plugin for Antigravity (AGY). It ports [`pstack`](https://github.com/cursor/plugins/tree/main/plugins/pstack) into 57 standalone skills, including 24 `principle-*` skills and 22 progressive `playbooks/`, with no Cursor dependencies.

## Origin

`agypo` is ported from Lauren Tan's ([@poteto](https://github.com/poteto)) MIT-licensed [`pstack`](https://github.com/cursor/plugins/tree/main/plugins/pstack) plugin in `cursor/plugins`. The name combines AGY (Antigravity) and `po` (`poteto` and `poteto-mode`).

`pstack` counters bloated diffs, unverified claims, and premature abstraction with modular engineering principles, task playbooks, and live verification. Because the upstream plugin depends on Cursor tools and internal infrastructure, `agypo` keeps the methodology and skill boundaries while mapping every workflow to Antigravity built-in tools with no always-on rules.

## Features

- **Skills only, zero always-on overhead.** No `rules/AGENTS.md`, no blocking hooks, and no global config mutations. Default chats, global `GEMINI.md`, and repo `AGENTS.md` stay untouched until you invoke a skill.
- **Standalone and progressive.** All 57 skills live as independent `skills/<name>/SKILL.md` files. Invoke any skill directly, or run `/agypo-mode` to load `playbooks/` and `principle-*` skills on demand.
- **No Cursor dependencies.** Removes Cursor, Bugbot, Origin, Graphite, Grok Automations, and `cursor-team-kit`. Maps workflows to Antigravity built-in tools: `invoke_subagent` with `Workspace="share"` or `"branch"`, `run_workflow`, `swarm`, `update_steps`, `ask_question`, a routable `ui-verify` slot (defaulting to the built-in `browser` subagent), `/goal` with `schedule`, AGY transcript paths, and the `gh` CLI.

## Installation

Install globally across all projects (recommended):

```bash
git clone https://github.com/Evilcome/agypo.git ~/.gemini/config/plugins/agypo
```

To share inside one repository, place the plugin at `<repo>/.agents/plugins/agypo` or declare it in `.agents/plugins.json`.

Toggle the plugin on or off from Antigravity's **Customizations** page. Delete the directory to uninstall.

## Routing and guardrails

`agypo-mode` defines 7 built-in delegation slots (`explore`, `mechanical`, `implement`, `ui-implement`, `hard-reason`, `adversarial`, and `ui-verify`). All defaults use Antigravity built-in tools and work with zero configuration. To customize executors, fallback chains, or delegation boundaries without editing this repository, create a local routing file:

- **Precedence.** Current chat > `.agents/agypo-routing.md` > `~/.gemini/config/agypo-routing.md` > built-in defaults. Missing files or unlisted slots fall back to the built-in table. An exact skill or task name (such as `architect` or `interrogate`) overrides its parent slot. Within each scope, if `ui-implement` is omitted, it inherits an allowed `implement` route from that scope before falling back.
- **Executors and fallbacks.** Chain `subagent:<tier>` (including `subagent:browser:<tier>`), `swarm:<model>`, `cli:<command>`, and `self` left to right with `>` (`A > B > C`). Only current chat and `~/.gemini/config/agypo-routing.md` may define `cli:` routes unless the user explicitly approves a repo-local command. Fall through when a candidate is unavailable, hits quota limits, or misses a threshold in `notes`. Replies name the actual executor whenever an override or fallback fires.
- **Dispatch guardrails.** Add a `## Dispatch guardrails` section to define parent-only boundaries, blind-review isolation, review caps, or UI server ownership. Guardrails run before slot lookup and override coding delegation mandates, never blind judging or independent verification.

Example `~/.gemini/config/agypo-routing.md`:

```markdown
# Local agypo routing

| slot / skill | route | notes |
|---|---|---|
| explore | subagent:flash > subagent:inherit | Prefer lighter tier for read-only repo exploration |
| mechanical | subagent:flash > subagent:flash_lite | Transcript slicing and bulk lookups |
| implement | subagent:inherit | Routine feature work and refactoring |
| ui-implement | subagent:inherit | Complex frontend and UI implementation (layout, styling, interactive components) |
| hard-reason | subagent:pro | Complex root-cause debugging and deep analysis |
| architect | self | Routine design sketches stay in the parent (design comparisons use `design-review` or `arena`) |
| adversarial | swarm:claude-opus > subagent:inherit | Blind judging for `design-review`, `arena`, and `eval`, never pass `fork` |
| interrogate | cli:my-review-cli > subagent:pro > subagent:inherit | Pre-push read-only diff review (overrides `adversarial` for `interrogate`) |
| ui-verify | cli:my-browser-check > subagent:browser:flash > self | Parent starts and stops local servers and passes the target URL |

## Dispatch guardrails

- Keep small edits, routine bug fixes, final verification, and commits in the parent.
- Never pass `fork` or feed parent drafts into blind or adversarial reviews.
```

## Repository layout

```text
agypo/
├── plugin.json                     # AGY plugin manifest
└── skills/
    ├── agypo-mode/                 # Main router, worker.md, 22 playbooks/, and worktree-audit.sh
    ├── agypo-help/                 # Skill picker and prompting guide
    ├── principle-*/SKILL.md        # 24 standalone engineering principles
    └── <workflow>/SKILL.md         # 31 standalone workflow skills (architect, arena, interrogate,
                                    # swarm, correct, blast-radius, how, why, teach, tdd, recall,
                                    # reflect, ketchup, no-comments, unslop, benchmark-checklist,
                                    # figure-it-out, show-me-your-work, statechart, and more)
```
