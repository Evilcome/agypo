### Bug fix

**You own this task. Plan, review, verify.** Delegate investigation and the fix per the Delegation section, stay in the lead.

Be scientific. Every shipped line traces to runtime evidence. Belt-and-suspenders that "might help" is a hypothesis, not a fix. It does not ship. When evidence refutes a hypothesis, revert what it motivated. The smallest change the evidence justifies ships, nothing more.

1. Reproduce it yourself on the matching surface (project `verify-*` skill, the `ui-verify` slot for uncovered web/UI steps, or `run_command` for CLI/services), even when a debug protocol says to ask the user to reproduce. Ask the user only with a stated, specific reason your tools cannot reach the target, and only after driving it as far as it goes. If it won't reproduce directly, synthesize the trigger, tighten conditions, pin seeds/concurrency/iteration counts for flaky or race bugs, or instrument until it fires reliably.
2. Binary-search the cause. Form 3–5 falsifiable candidate hypotheses, then rule them out until one survives. Seed them with a trace of the affected subsystem and the **why** skill for regression history. Each pass, take the split that cuts the most remaining problem space, get runtime evidence, eliminate. When program state is unclear, add targeted instrumentation or logging and read it as the code runs. Don't guess. If two fixes sharing one premise fail, stop and apply **principle-attack-the-premise** to test the underlying assumption directly (environment, build cache, config order, lock ownership). Drive a long or stubborn hunt with `/goal` or `schedule` rather than manual polling. Confirm the surviving *mechanism* with runtime evidence before step 3's `architect` or an `interrogate` fan-out.
3. Plan the fix. If it crosses a function boundary, `architect` first. Delegate implementation via the `implement` slot (or `ui-implement` for frontend/UI fixes) per the Delegation section with a specific scope, and sweep sibling call sites for the same root cause.
4. Verify on the same surface. The original repro now passes and temporary instrumentation is removed. "Inconclusive" or wrong-surface is not a pass. Flag it. Unit tests show branch behavior, not bug absence.
5. Stage the commits so the failing repro lands before the fix in git history (never weaken existing assertions). See the **tdd** skill for the failing-test-first cadence when the bug has a cheap local test path. Skip it when the test would be expensive, integration-heavy, or unclear.
   This is the canonical **sequence-verifiable-units** principle skill, the failing test first and the fix on top.
6. Run **Opening a PR**.

**Reply:** what was broken, root cause, fix, how you verified. Describe the root cause as the first wrong decision or unhandled state and its code location, not as a symptom or patch summary such as "missing null check". Paste failing-then-passing repro output verbatim.
