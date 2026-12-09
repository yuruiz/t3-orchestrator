# Finding verification

Apply this protocol to every candidate finding (including testing and simplicity concerns) to separate demonstrated defects from plausible stories. Complete source proofs suffice; do not require execution when source proves reachability and impact.

## Falsification pass

Keep compact working notes covering target/layer, claim, trigger, concrete path, evidence, and counterevidence:

1. **Check the delta.** Trace the same path at base and head. Classify attribution into three buckets: **directly introduced** (by the PR's design), **regression of prior fix** (introduced by a follow-up fix commit from an earlier review round — treat as an immediate divergence signal), or **newly exposed pre-existing debt** (unchanged code exposed only because this change enables or defaults to an existing subsystem). Route unrelated pre-existing defects outside the report; route newly exposed pre-existing debt to follow-up unless it violates an explicit PR goal or causes a P0/P1 correctness, safety, or availability defect. (A requested whole-codebase audit has a different scope.)
2. **Prove the trigger is legal.** Verify callers, defaults, admission rules, backend semantics, and lifetime contracts; do not invent callers or workloads. External contracts establish reachability for public API/ABI/FFI/plugin/callback entrypoints, and invalid inputs still matter at boundaries that promise validation.
3. **Search for the defense.** Inspect locks, guards, ownership, early-exit cleanup, and retry/recovery at the actual enforcement layer, including unchanged callers and callees. Explain why existing defenses fail to cover the trigger.
4. **Derive the consequence.** Trace to externally observable behavior: ordered interleaving for concurrency, authoritative state and restart/reader behavior for persistence, or workload-dependent scaling/cost delta for performance.
5. **Verify minimally.** Run the smallest decisive check (test, trace, sanitizer, or controlled benchmark) when execution resolves uncertainty. Otherwise record the source proof or exact unresolved link; inability to run a test neither proves nor refutes a defect.

## Disposition

- **Confirmed:** Reachable path, consequence, and counterevidence are established by execution or complete source proof; disclose whether executed.
- **Unresolved:** A material premise remains unknown; report the bounded question and settling evidence under validation gaps instead of downgrading it to a low-severity defect.
- **Rejected:** Prevented by existing guards, unchanged in scope, intentionally supported, or merely stylistic; omit from findings.

A missing test alone does not prove a production bug—report a coverage finding only when a changed contract lacks a necessary regression guard or breaks a concrete repository requirement, else note it as a verification gap. No local caller alone does not prove dead code at a public API, plugin, callback, generated, or FFI boundary.

## Severity and reconciliation

Use the repository's rubric when provided; otherwise: **P0** immediate, broadly applicable catastrophe; **P1** serious defect needing prompt repair; **P2** concrete, bounded defect; **P3** minor actionable defect. Base severity on established preconditions and impact; keep optional style or uncoupled restructuring ideas outside defect findings.

Classify each confirmed item as **blocking** (directly introduced or `regression of prior fix` P0/P1, directly introduced or `regression of prior fix` correctness/concurrency/safety/control-plane P2, newly exposed pre-existing debt that violates an explicit PR goal or reaches P0/P1, or a **structural blocking finding** where a flawed PR design or abstraction hits a structural trigger below) or **non-blocking / follow-up** (other newly exposed pre-existing debt, unmeasured micro-optimizations, and P3 items). When no blocking items remain, do not block merge on follow-up or P3 items alone.

Cluster findings into a **shared mechanism** using objective anchors rather than file proximity alone. Distinct findings belong to the same mechanism when they: (a) read or mutate the same newly introduced/modified state fields or flags, (b) share the same lock, persistence, recovery, or protocol boundary, or (c) pass the **counterfactual deletion test** (removing or reverting one introduced PR mechanism eliminates all of them together). Findings that merely coexist in one file or PR without shared state, boundary, or premise stay standalone.

Escalate a mechanism to a **structural blocking finding** when any trigger fires:
- ≥2 confirmed findings hit the same mechanism (at least 2 blocking, or 1 blocking plus ≥1 non-blocking sharing that mechanism),
- ≥1 confirmed `regression of prior fix` finding hits that mechanism, or
- the mechanism breaks a clean baseline invariant or cross-module compatibility/rollback boundary disproportionately to its real production need.

Assess **remediation scope** alongside severity. Keep the smallest useful fix for isolated standalone defects. Whenever a point patch would **add new mutable state/flags, widen a lock scope, add special-case repair/rollover branches, or preserve a cross-module compatibility break**, or expands into untouched subsystems, flag it as **scope-expanding** and forbid offering only the point patch: pair it with a **mechanism-removal / baseline-invariant-restoration** alternative (or minimal containment / follow-up PR) and prefer simplifying or removing flawed PR mechanisms within touched files over stacking point patches.

Resolve reviewer disagreements in source/tests (agreement is not evidence). Deduplicate identical root causes, triggers, and remedies, and cluster distinct defects that share a mechanism under one structural root cause before reporting standalone items. Re-check the pinned target before publishing any authorized remote review.
