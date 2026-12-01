---
name: swarm
description: "Fan out N parallel workers, drain them, and return one report. Use for /swarm, 'swarm this', or parallel coverage, races, gauntlets, and exploration."
---

# Swarm

## Start

Open an `update_steps` checklist with one entry per phase before launching anything.

1. Frame
2. Fan out
3. Aggregate
4. Report

## Phase A: Frame

1. State the done predicate and the artifact or report the fan-out must return.
2. Choose the shape. Partition into slices, race N workers on identical briefs, or mix both. For a race or mixed shape, declare `first pass`, `rank all`, or `best-of` before spawning.
3. Read the Delegation section of the **agypo-mode** skill and resolve each slice's execution mechanism and route from its routing table:
   - **Standard parallel fan-out:** resolve each slice's slot (`explore`, `mechanical`, `implement`, `ui-implement`, `hard-reason`) from the routing table and spawn parallel workers (`TypeName="self"` for writable/execution workers, `TypeName="research"` for read-only exploration).
   - **Large scripted fan-out / staged pipelines:** use `run_workflow` (see the `run-workflow` skill) with each agent's tier resolved from the same routing table.
   - **Cross-model race or explicit `swarm:<model>` route:** inspect available models with `swarm(action="models", all=true)` and assign explicit models per arm (never pass `fork` for blind or adversarial runs).
4. Give each worker its own isolated workspace (`Workspace="share"` or `"branch"`) when it writes, or `Workspace="inherit"` for read-only verification. When workers verify or measure commits, each brief names the exact SHAs. A measurement brief also names the method (sample count, what one sample is, order). The worker records both in its result.

## Phase B: Fan out

Spawn all N workers in parallel in one turn. If a worker must check out a non-default branch or commit, include the exact branch/SHA checkout step in its brief.

Every brief stands alone. Include the goal, scope, exact slice or race arm, how to verify, and what to report. Reports use `PASS`, `ISSUES`, or `BLOCKED` with evidence. A worker that can prove a defect reports `ISSUES` and lists every issue it can prove, not only the first. Wait reactively for completion notifications rather than polling.

If a worker drops out, proceed with N-1 and note it.

## Phase C: Aggregate

Read the terminal results. Drop a result that does not record the SHAs and method its brief names, and respawn a fresh worker once. After a second miss, record a gap. A gap does not count as a pass. For coverage, every required slice needs a result. For a race, apply the selection rule declared up front (`first pass`, `rank all`, or `best-of`). Do not paste raw worker dumps.

## Phase D: Report

Return one consolidated in-chat report with a result table, issue one-liners, gaps or dropouts, and the race rule when used.
