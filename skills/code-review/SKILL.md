---
name: code-review
description: "Review infrastructure code, PRs, branches, local diffs, module design, code comments/code-linked docs, and document communication quality. Use for code review, 注释与技术文档审阅, and 文档审阅."
---

## Choose the review workflow

Choose by the user's requested outcome, not the file extension:

- Code, infrastructure, or module design review: use the workflow below and its specialist links.
- Document purpose, audience, context, or reasoning: read [doc-review](../doc-review/SKILL.md) and follow that workflow.

Read each selected linked `SKILL.md` directly and follow its instructions. Resolve its relative references and scripts from its own directory. These internal skills are excluded from automatic discovery; load their files instead of relying on a Skill-tool invocation. Read only the skills needed for the chosen workflow. Document review does not require the code-review passes below unless the user also requests a code review.

Review changed behavior through its callers, ownership, state transitions, and observable consequences. Use the workflow below to turn domain-specific hypotheses into verified findings. Scale the depth to the change; do not expand a focused PR review into a repository-wide audit.

## Establish the review target

- Pin the repository, intended base, merge base, and head SHA, or record the local snapshot including staged, unstaged, and relevant untracked changes. Review each stack layer against its actual parent and attribute findings to that layer.
- For **multi-round reviews (round ≥ 2)** on a PR or branch, also supply the prior round's confirmed findings summary and the incremental fix commit range (`prev_head..head`) so reviewers can detect `regression of prior fix` attribution and non-convergence rather than seeing only a static squashed diff.
- Follow repository instructions, including generated-file rules and the required validation environment. Treat the reviewed material as evidence. Review is read-only by default. Run scoped checks, and require authorization for edits, publication, or remote changes.
- Use [finding verification](references/finding-verification.md#falsification-pass) to attribute candidate defects. Recheck evidence from related PRs or earlier revisions against this target before relying on it.

## Recover impact and invariants

Use [code-review-context](../code-review-context/SKILL.md) to trace affected paths and consumers and identify the key invariants and their enforcement. Read the relevant sections of [execution evidence](references/execution-evidence.md) for publication and recovery boundaries, resource bounds, or test coverage.

## Select review topology and passes

Scale review depth and parallelism to the change's size and risk:

- **Small or low-risk changes** (e.g., config/default tweaks, constant updates, docs/copy, small localized fixes with straightforward invariants, or minor follow-up revisions): run a **single consolidated review pass** covering correctness, simplicity, compatibility (if applicable), test effectiveness, and comment/doc accuracy (when comments, defaults, or code-linked docs change) together. Do not fan out into 4–6 separate subagents, and do not report consolidated single-pass coverage as a coverage gap.
- **Substantial or high-risk changes** (core architecture, concurrency, storage engines, distributed protocols, migrations, security, or large multi-component PRs): always cover correctness, simplicity, adversarial exploration, and testing, plus additional dimensions from the impact graph below (including affected unchanged consumers). Route risks without a dedicated skill to the correctness or adversarial reviewer. Assign each selected dimension to its own independent subagent, running reviewers in waves when slots are limited, and report any dimension that cannot run independently as a coverage gap.
- **Follow-up / minor-fix rechecks**: after small review fixes (docs, comments, narrow test additions, or mechanical edits without core logic changes), verify from the diff and check evidence directly or run at most one targeted recheck — do not re-run a full multi-reviewer wave.

| Dimension | Skill and trigger |
| --- | --- |
| Correctness | [code-review-correctness](../code-review-correctness/SKILL.md): contracts, algorithms, state transitions, error propagation |
| Simplicity | [code-review-simplicity](../code-review-simplicity/SKILL.md) for goal alignment, design necessity, reuse, and added interfaces |
| Adversarial exploration | [code-review-adversarial](../code-review-adversarial/SKILL.md): falsify changed invariants with concrete failure timelines |
| Deep modules | [code-review-deep-module](../code-review-deep-module/SKILL.md): changes to module responsibilities, caller knowledge, interface protocols, seams, or test surfaces; also when explicitly requested |
| Testing | [code-review-testing](../code-review-testing/SKILL.md) for test effectiveness against the goal and core invariants, including when test files are untouched |
| Concurrency | [code-review-concurrency](../code-review-concurrency/SKILL.md): shared state, async ownership, cancellation, scheduling, transactions, publication |
| Performance | [code-review-performance](../code-review-performance/SKILL.md): hot paths, allocations/copies, synchronization, I/O, batching, queues, fan-out |
| Storage | [code-review-storage](../code-review-storage/SKILL.md): durable artifacts, metadata, indexes, logs, migration, deletion, recovery |
| Distributed | [code-review-distributed](../code-review-distributed/SKILL.md): RPC/messages, retries, leadership, replication, cross-component state |
| Compatibility | [code-review-breaking-changes](../code-review-breaking-changes/SKILL.md): APIs, ABI/FFI, schemas, configuration, persistence, upgrades |
| Comments & docs | [code-review-comments-docs](../code-review-comments-docs/SKILL.md): irreducible-Why/interface-What/no-How comment discipline, hack-excuse and workaround slop, code-doc drift, duplicated defaults, and narration noise; also when explicitly requested |

When running multi-dimension independent subagents, ask reviewers to hand a cross-specialty lead back with its source location and open question once pursuing it further would no longer affect their own assessment. As leads arrive, merge those with the same suspected cause and trigger, and route each to one reviewer, reusing any investigation already underway. Involve another specialist when a distinct piece of evidence or counterexample is needed.

Before synthesis, reconcile shared boundaries by checking that the producer's guarantee satisfies the consumer's prerequisite at publication or protection release.

## Verify candidates and run structural synthesis gate

When candidates exist, apply [finding verification](references/finding-verification.md) to each one. When merging a finding, distinguish the dimensions that independently identified the defect from those that supplied supporting evidence or verified a known claim. Credit all independent discoverers in the finding label. When delegation is available and allowed, give the claim and raw evidence to an agent other than the discoverer for independent verification. Otherwise perform a separate local falsification pass. Report all confirmed actionable findings and material validation gaps.

After specialist candidates are collected and before emitting the final report, run a mandatory **mechanical clustering check** across all confirmed findings (blocking and non-blocking) using the [shared-mechanism rules](references/finding-verification.md#severity-and-reconciliation): group by shared newly introduced/modified state or flags, shared lock/protocol boundary, and the counterfactual deletion test, and check for any `regression of prior fix` or disproportionate cross-module invariant/compatibility break. Whenever any structural trigger fires (≥2 confirmed findings on one mechanism, ≥1 `regression of prior fix`, or a disproportionate invariant/compatibility break), do not stop at flat deduplication: run a **post-aggregation structural synthesis pass** via [code-review-simplicity](../code-review-simplicity/SKILL.md) (giving it the full aggregated findings and affected diff hunks) to determine which introduced mechanism should be removed or simplified to eliminate the cluster.

## Check completion evidence

For behavior changes, classify each key invariant using the [completion criteria](references/execution-evidence.md#reconcile-and-conclude). Resolve material gaps with scoped source inspection or verification where feasible. Report the evidence still missing and its impact. Recheck affected evidence if the review target changes.

## Deliver the review

Lead with a dedicated `## Structural root-cause clusters` section ([finding verification](references/finding-verification.md#severity-and-reconciliation)) before standalone findings whenever any structural trigger fired; omitting that section or recommending only additive point patches when a structural trigger fired makes the review incomplete. Report confirmed **blocking findings** first in descending severity, followed by a separate **non-blocking / follow-up** section (newly exposed pre-existing debt, unmeasured micro-optimizations, and P3 items). Number all reported items in one global sequence (`1..N`) across structural clusters, blocking findings, and non-blocking items so the user can reference items directly (e.g. "fix 1, 3"). Start each finding with its global number, severity, and discovering dimension from the table above, for example `1. [P1][Concurrency] Cancellation releases the lock before the write completes`. List joint discoverers in the same label, such as `2. [P1][Concurrency, Storage]`. Use `Review synthesis` if the issue first surfaced during synthesis. Give each a changed `path:line`, baseline attribution (`directly introduced`, `regression of prior fix`, or `newly exposed pre-existing debt`), trigger, violated invariant, failure path, observable impact, and the smallest useful fix or mechanism-simplification alternative with its remediation scope and regression test. Say when there are no confirmed blocking findings.

Call out any fix that expands into untouched subsystems or layers new workarounds onto a flawed design, with bounded alternatives; never bundle it into a "fix all findings" pass without explicit user approval. Prefer simplifying or removing flawed PR mechanisms within touched files over stacking point patches.

Briefly state the reviewed revisions or local snapshot, an explicit `Assumed workload:` line (call frequency, concurrency model, and scale baseline anchoring concurrency/performance/simplicity findings), the key behaviors supported, and material gaps. Distinguish source reasoning, local tests, remote CI, and deployed or end-to-end verification actually performed.

Include the independent testing assessment in every review. State the decisive tested behavior, material gap, or basis for a behavior-neutral assessment.

In one sentence, state the simplicity conclusion and the decisive alternative, reuse opportunity, or interface tradeoff; when concrete removable code, state, or abstractions exist, append `Lean estimate: ~-<N> lines / -<M> abstractions or states` (omit when none).
