### Visual parity

**You own pixel-exact equivalence. The baseline is the spec. You do not touch it.** Equivalence is verified by image diff, not by eye.

1. Establish the baseline first, before any migration: a visual regression harness that screenshots the current component across its states, plus the target when matching two implementations. No baseline, no parity claim. A blocking prerequisite, not a follow-up.
2. Anti-shortcut clauses, stated and held: no harness modifications, no baseline tampering, no component restructuring to make a diff pass. If the baseline looks wrong, stop and ask, don't edit it.
3. Migrate one component at a time. Parallelize across isolated worktrees via the `ui-implement` slot per the Delegation section (e.g. `Workspace="share"` for native subagents, or separate worktrees for parallel CLI or `swarm` workers), one owner per component (the **separate-before-serializing-shared-state** principle skill). Shared primitives migrate first as a blocking phase.
4. Verify each component against its baseline via image diff on the matching surface (project `verify-*` skill, the `ui-verify` slot for uncovered web/UI steps, and a pixel-diff script). A nonzero diff is a fail. Investigate the pixel delta and iterate per component until the diff is zero (pair with `/goal` or `schedule` for large component sets).
5. Run **Opening a PR** per component or per safe batch.

**Reply:** components migrated, the diff result for each, the baseline harness location, what's left.
