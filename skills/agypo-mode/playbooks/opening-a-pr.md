### Opening a PR

Invoked at the end of every other playbook.

Work from a git worktree (or isolated `Workspace="share"` / `"branch"`) off trunk, and keep unrelated work out of it. Rebase into small, landable commits. Strip speculative code, debug prints, and unnecessary comments over the diff before commit (pair with `/no-comments` and **principle-laziness-protocol**).

Title: `type(scope): subject`, naming a real symbol when one carries the change. Body: a one-minute briefing under 40 lines with these `##` headings in order, dropping empty ones: `## Why`, `## What changed`, `## Scope`, `## Tradeoffs` (only rejected alternatives a reviewer would otherwise ask about), `## Blast Radius`, `## Verification`.

Stack follow-ups by base branch. Open PRs ready for review with `gh pr create` (without `--draft`). Opening a PR does not start a babysit.
