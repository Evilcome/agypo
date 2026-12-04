---
name: architect
description: "Sketch types, signatures, and module structure before code, then stay in the loop while implementation fills in. Use for /architect, 'architect this', 'design this', or non-trivial work where jumping to code would lock in the wrong shape."
---

# Architect

Before writing code, trace every system the change touches, then sketch two different shapes for it (types, signatures, module boundaries) and pick the one where each piece of state has one owner, each task has one way to do it, and callers need to know least. Redesign instead of patching if workarounds repeat.

When comparing non-trivial design options or presenting alternatives to the user, run one zero-context blind review via the `design-review` override or `adversarial` slot per the Delegation section of the **agypo-mode** skill. Pass only goals, constraints, and file pointers. Never include your own draft. For a large or contested design, run the **arena** skill instead of sketching alone.
