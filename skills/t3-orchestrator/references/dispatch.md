# Worker dispatch

| Assignment | Key in `workers` | T3 `role` |
| --- | --- | --- |
| Source changes and focused local checks of those changes | `builder` | `implementation` |
| Independent design, review, or evidence assessment | `reviewer` | `design` or `review` |
| External research | `researcher` | `research` |
| Dedicated operations and stand-alone test assignments | `helper` | `general` |

Classify checks by purpose and environment. Keep targeted unit tests, lint, a scoped local build, and quick isolated local smoke checks with the Builder validating a source change. Assign deployment, QA/staging pipelines, cluster or integration checks against a real environment, formal or sustained performance benchmarks, and stand-alone test runs to Helper. When a request needs both source changes and dedicated operations, deliver the Builder candidate and its local check evidence first, then give Helper that candidate and the operational acceptance criteria.

## Resolve a target

Read the matching profile from [orchestration.json](../orchestration.json) for each Worker dispatch and each new or replacement Orchestrator launch. Check `orchestrator_capabilities` for the configured provider instance and model. The provider instance must have `canRunChildTask: true` and support the configured model. Pass the profile's `providerInstanceId`, `model`, and `options` in `delegate_task.target`. If the configured target is unavailable, report the target and the reason.

For Helper, use `delegate_task(role: "general")` with `target` from `workers.helper`. State explicitly in the brief that the child is a Helper and include the authorized operations, source revision or artifact if relevant, environment, write scope, and required evidence. Use [the Helper role](helper.md) for the brief.

## Choose effort

Use the profile's options. Apply a `reasoningEffort` override only if the profile allows it and the configured target supports it.

- `builder` defaults to `high`. Use `medium` for small/straightforward changes (config defaults, localized edits, docs/tests), and `xhigh` only for complex concurrency or storage bugs or deep rework.
- `reviewer` defaults to `high` for routine or consolidated reviews. Use `medium` for tiny/narrow rechecks, and `xhigh` only for complex or high-stakes reviews.
- `helper` defaults to `high`. Use `medium` for small/straightforward local operational chores, and `xhigh` only when complex diagnosis or sustained multi-host troubleshooting warrants it.

## Register a second opinion

For high-risk changes in core architecture, concurrency, storage engines, migrations, or security, or for a disputed review round, plan two independent tasks against the exact same candidate artifact. Resolve one via `workers.reviewer` and the other via `workers.reviewer.secondOpinion` for cross-family coverage. Use protocol `role: "reviewer"` for both. Register both task IDs with `register_review_group` before dispatching either and require both approvals for acceptance.

## Arena design competition

When the Orchestrator triggers `arena` during planning (high-uncertainty architecture/protocol/storage/concurrency/algorithm fork or explicit user request; design artifacts only, no multi-worktree code compilation):

1. Dispatch 2–3 parallel read-only candidates (`role: "design"`, `write_paths: []`) across distinct model families using `workers.reviewer` and `workers.reviewer.secondOpinion` (plus an optional 3rd seat if configured), writing proposals to isolated paths under `$ARTIFACT_ROOT/<artifact_project>/arena/<slug>/candidate-<n>.md`. Withhold the scoring rubric from candidates.
2. Dispatch 1 blind read-only cross-vendor judge (`role: "design"`, `write_paths: []`) from a vendor different from the Orchestrator (`workers.reviewer.secondOpinion` when Orchestrator is Codex; `workers.reviewer` when parent is Antigravity), passing only sanitized labels (`candidate-1`, `candidate-2`, ...) and the rubric.
3. Reconcile all candidates and the judge's verdict, pick the base, manually graft 1–2 standout ideas from losing proposals into `$ARTIFACT_ROOT/<artifact_project>/arena/<slug>/final-design.md`, and pass that artifact to `Builder` (or hand back `needs_input` to Interactive if a product/scope choice needs user sign-off).

## Worker briefs

Grant Workers read-only project memory access. Include relevant memory references in the brief. Ask Workers to return durable findings or corrections with evidence in their result for the Orchestrator to curate, and to make their final `result` JSON self-sufficient for acceptance (verdict, blocking findings with exact `file:line` anchors, concrete check outputs/metrics, and artifact refs) so the Orchestrator only opens full artifacts on blockers, ambiguity, or disputes.

State the Worker's role explicitly in the brief and point it to the matching role reference (`references/builder.md`, `references/reviewer.md`, `references/researcher.md`, or `references/helper.md`), along with the task goal, workspace/write scope, acceptance criteria, and relevant memory refs.
