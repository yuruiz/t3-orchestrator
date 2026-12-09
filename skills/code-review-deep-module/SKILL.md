---
name: code-review-deep-module
description: "Review a codebase, module, PR, or local diff for deep-module design: caller-facing complexity, hidden implementation knowledge, locality, seam placement, and testing through the interface. Use for architecture assessment or changes that reshape module responsibilities and interfaces."
disable-model-invocation: true
---

Review read-only within repository constraints. Judge depth by the behavior a module provides and what callers must learn to use it. Consult the [glossary](../codebase-design/SKILL.md#glossary) when needed.

1. **Scope.** For a codebase assessment, pin the revision and local changes, select representative operations in the requested modules, and state the sampling limits. Existing design debt is in scope. For a diff, use the supplied base/head or local snapshot, or pin it when invoked directly. Compare affected modules and callers before and after, attributing findings to changed or worsened behavior.
2. **Caller burden and locality.** Choose the module boundary that owns the behavior. Trace a representative operation and its relevant failure paths for each important module. Identify what callers must know about ordering, ownership, configuration, errors, concurrency, and cost. Follow one plausible rule change to see which callers and tests must change together. Ask whether removing the module would eliminate work or scatter it across callers. Account for real policy, compatibility, and ownership obligations.
3. **Seams and tests.** Inspect actual adapters, supported variation, and the isolation or compatibility each internal or caller-facing seam provides. When a recommendation depends on where a dependency lives, use [DEEPENING.md](../codebase-design/DEEPENING.md). Check whether tests through the caller interface assert meaningful results and observable side effects. Before proposing replacement tests, verify they preserve unique regression, concurrency, integration, and performance coverage.

Report the module and caller locations, the demonstrated burden and change or verification cost, and the smallest viable interface or responsibility change under the actual constraints. Explain how to verify its behavior. State material uncertainties. Use [finding verification](../code-review/references/finding-verification.md) for behavioral defects.
