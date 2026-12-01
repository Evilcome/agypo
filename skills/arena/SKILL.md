---
name: arena
description: "Spawn N parallel candidates at the same task, pick a base, graft the strongest parts of the losers into it. Use for /arena, 'arena this', 'throw it in the arena', or when one attempt at a non-trivial artifact would lock in the wrong shape."
---

# Arena

Open an `update_steps` checklist with one entry per phase (Frame, Fan out, Cross-judge, Pick, Graft, Verify) before launching anything.

## Phase A: Frame

Every candidate gets the same prompt, so the prompt is the contract.

1. State the artifact each candidate is producing.
2. Derive the rubric, 3–6 concrete gradeable criteria for what success looks like on *this* task. It is the picker's tool in Phase D. Candidates only see the task.
3. Read the Delegation section of the **agypo-mode** skill and resolve the candidate lineup from its routing table:
   - **Default (same-family parallel candidates):** route through the `hard-reason` (or `implement` / `ui-implement`) slot across N independent isolated workspaces (`Workspace="share"` or `"branch"`), spawning multiple directions when exploring distinct architectures.
   - **Cross-model lineup (when `adversarial` routes to `swarm` or `/swarm` is active):** inspect available models via `swarm(action="models", all=true)` and assign distinct model families with `workspace="share"`, keeping at least two runners and never passing `fork`.
4. Give each candidate its own output location (an isolated worktree via `Workspace="share"` / `"branch"`, or `/tmp/arena-<slug>/candidate-<n>/`), per the **separate-before-serializing-shared-state** principle skill.

## Phase B: Fan out

Spawn all N candidates in parallel in one turn, each with the task, the path to the shared grounding, its own output path, and instructions to produce the artifact and a short rationale naming the alternatives it considered and what it rejected. Subagents notify automatically when done—do not poll in a loop.

If a candidate produces no output, proceed with N-1 and note the dropout.

## Phase C: Cross-judge

After all Phase B candidates complete, read and resolve the `adversarial` slot per the Delegation section of the **agypo-mode** skill, then spawn one read-only judge to score each candidate by sanitized path label against each rubric criterion and recommend a base:
- Prefer a different model family than the parent when available (via `swarm` using another vendor's model from `swarm(action="models", all=true)`, never passing `fork`), or the configured external read-only CLI reviewer.
- Otherwise fall through the `adversarial` slot's fallback chain to a fresh read-only subagent and note that cross-vendor judging was skipped.

## Phase D: Pick a base

Read every candidate end to end before picking. Score each against the rubric criterion by criterion, not on holistic feel, and compare with the cross-judge when Phase C ran one. Agreement on the base confirms the pick. Disagreement means one of you is biased or the rubric was ambiguous. Read both rationales before deciding.

Pick the base a future maintainer can extend most easily without breaking invariants. When two feel tied, prefer the cleaner boundary or smaller API, per the **principle-laziness-protocol** skill.

## Phase E: Graft

Walk each losing candidate once more for what is worth porting into the base, usually one or two things per candidate, not most of it. Fold each graft in by hand, per the **principle-redesign-from-first-principles** skill, so the result stays coherent under one mental model. Don't paste mechanically.

If the candidates converge on one shape, that is strong agreement. Note it and ship the consensus shape. No graft is needed. If they wildly diverge, Phase A was under-specified. Reframe and re-run rather than averaging the divergence.

## Phase F: Verify

Verify the synthesized artifact like any other output, per the **principle-prove-it-works** skill. If verification finds a problem the arena missed, either Phase A was wrong (re-frame and re-run) or a candidate caught it and you missed the graft (go back to Phase E). Don't paper over it. Clean up any temporary `swarm` workers when done.

## Outputs

One synthesized artifact, with a short synthesis note alongside naming the base and why, the cross-judge's verdict or that Phase C skipped cross-vendor judging, each graft with its source candidate, what was rejected and why, any convergence or dropouts, and the verification result.
