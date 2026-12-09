---
name: arena
description: Run a lightweight multi-model design competition (Fan out -> Blind cross-judge -> Pick -> First-principles graft) for high-uncertainty architecture, protocol, storage, concurrency, or algorithm decisions without building multiple code worktrees. Used both when invoked directly and automatically by t3-orchestrator during request planning when design-fork triggers fire.
---

# Arena (Design Competition & Graft)

Run 2–3 parallel cross-family design candidates against the exact same problem, blind-judge them with an independent cross-vendor model, pick the strongest base, and manually graft 1–2 standout ideas from losing proposals into one coherent design.

Scoped to **design, interfaces, data shapes, state machines, and algorithm/protocol choices** (pure design artifacts, no multi-worktree code compilation).

## Trigger & Skip Gate (Avoid Token Waste)

- **Trigger Arena when** any of the following holds:
  1. High-uncertainty architecture, storage format, concurrency/distributed protocol, or core algorithm decision with ≥2 genuinely viable shapes.
  2. High-cost one-way-door boundary (public API, persisted metadata/schema, wire protocol, major module decomposition) with no clear precedent in the repo.
  3. The user explicitly requests competing proposals or invokes `arena`.
- **Skip Arena when** the task is a localized/mechanical edit, straightforward bug fix with clear root cause, config/doc change, or an already-settled design ready for Builder implementation.

## Phase A: Frame

1. **State the concrete design deliverable:** exact types/data shapes, state transitions, ownership/module boundaries, failure/recovery paths, and explicit non-goals (no full implementation code).
2. **Write the rubric (3–6 concrete gradeable criteria)** tailored to this task (e.g., invariant enforcement, blast radius/migration cost, failure recovery simplicity, performance ceiling, extensibility). **Hold the rubric back from candidates** so they optimize for the problem rather than gaming criteria.
3. **Select cross-family candidates** from `t3-orchestrator/orchestration.json` (or available providers via `orchestrator_capabilities`):
   - Default 2–3 read-only seats spanning distinct model families (e.g., `workers.reviewer` on Codex + `workers.reviewer.secondOpinion` on Antigravity/Gemini or Claude, plus an optional 3rd contrasting seat when warranted).
   - Allocate isolated artifact paths under `$ARTIFACT_ROOT/<artifact_project>/arena/<slug>/candidate-<n>.md` (or return self-contained proposals directly). No extra git worktrees needed.

## Phase B: Fan Out

Launch all candidates in parallel with identical grounding (goal, repo constraints, relevant `t3-memory` refs, affected `file:line` pointers, and deliverable shape—**never the rubric** and never mentioning other candidates).

Require each candidate to output:
- Concrete design (data shapes, boundaries, state transitions, failure handling)
- Short rationale naming the alternatives it considered and rejected
- Key risks / unproven assumptions

If a candidate fails or times out, proceed with `N-1` (minimum 2 for comparison) and note the dropout.

## Phase C: Blind Cross-Judge

Once candidates finish, launch **1 read-only judge** from a **vendor different from the parent/Orchestrator** (e.g., `workers.reviewer.secondOpinion` when Orchestrator is Codex; `workers.reviewer` when parent is Antigravity).

- Pass only **sanitized labels** (`candidate-1`, `candidate-2`, ...) + the design proposals + the hidden rubric. **Never reveal model or provider names.**
- Judge scores each candidate criterion-by-criterion (not holistic feel), flags fatal flaws or hidden complexity, and recommends one Base plus specific graftable ideas.

## Phase D: Pick & Graft

Read every candidate end-to-end and compare against the Cross-Judge verdict:
- **Convergence:** If candidates converge on the same core shape, treat it as strong confirmation and adopt the consensus shape directly (no graft needed).
- **Wild divergence:** If candidates solve different problems, Phase A framing was under-specified—clarify constraints (or escalate an unresolved product fork to Interactive/user) instead of averaging incompatible designs.
- **Disagreement with judge:** Reconcile both rationales before choosing; never rubber-stamp blindly.
- **Pick Base:** Choose the shape a future maintainer can extend most safely without breaking invariants (tie-breaker: cleaner boundary and smaller surface).
- **Graft:** Inspect each losing candidate for 1–2 genuinely superior ideas (e.g., a cleaner invariant, sharper failure recovery, simpler data layout) and fold them into the Base **by hand from first principles** so the final design shares one coherent mental model. Never mechanically stitch fragments together.

## Phase E: Handoff

Write one finalized design artifact (e.g., `$ARTIFACT_ROOT/<artifact_project>/arena/<slug>/final-design.md`) and a concise **Synthesis Note**:
- Chosen Base & why
- Cross-Judge verdict (and any disagreement resolved)
- Grafts applied (what + from which candidate) and notable rejected alternatives
- Open decisions or one-way-door tradeoffs requiring user confirmation

When orchestrated by `t3-orchestrator`:
- If the design resolves purely technical choices within the request's `allowed_actions` and `scope`, hand the finalized design directly to `Builder` as `inputs`.
- If the design reveals a genuine product/preference fork or requires expanding scope/authorization, emit a `notice(status: "needs_input")` to Interactive with the concise Synthesis Note before dispatching `Builder`.
