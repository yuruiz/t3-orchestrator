---
name: code-review-testing
description: Assess test effectiveness in every code review. Check whether tests protect the change's goal and core invariants through production interfaces, meaningful assertions, and faithful verification environments.
disable-model-invocation: true
---

Evaluate testing in every review, including changes that leave test files untouched. Use the request and supported contracts to derive the intended outcome and affected core invariants. Consult relevant domain vocabulary and design decisions when they define the behavior under test. For a change with no affected behavior, check the repository's applicable verification requirements and state the basis for the assessment.

## Judge the tests against the behavior

- For each affected core invariant, identify a concrete failure and the test that would catch it. Trace the real entrypoint to an observable result, error, or effect. Use [test evidence](../code-review/references/execution-evidence.md#test-evidence) to check the initial state, fault or pause point, competing operation, and assertions.
- Verify that expected results come from a contract, worked example, or independent oracle. Check that fixtures and doubles leave the relevant production logic in the path. Use failure injection at dependency boundaries to exercise real retry, recovery, or concurrency logic. A mock interaction is useful evidence when the interaction itself is contractual.
- Ask whether the test would fail if the invariant were violated and survive if only the implementation were refactored. Use actual regression evidence when available. Evaluate added cases by the distinct failures or inputs they protect. Inspect repeated implementation assertions and high line coverage for important behaviors they leave unguarded. Consult the [TDD examples and environments](references/tdd-review.md) for relevant cases.

## Verify in the right environment

Select scenarios from the changed contract. Check authoritative state and reader behavior after recovery, deterministic interleavings for concurrency, actual error classification and retry behavior, and affected versions, defaults, and feature modes. Include generated-artifact checks when required. Use real backends or integration environments when their semantics determine the result.

Run scoped checks in the repository-prescribed environment. Track the revision, relevant backend and configuration, and what was actually executed. Distinguish tests inspected, source reasoning, local execution, CI, deployed verification, and proposed regressions. Explain material checks that could not run.

## Return the testing assessment

Summarize which core guarantees are guarded. For material coverage gaps, name the failure the current tests would miss and the smallest test that would catch it. Report a coverage finding when a necessary regression guard is missing or a concrete repository requirement is violated. Use [finding verification](../code-review/references/finding-verification.md) for candidate defects and state unresolved evidence as a gap.
