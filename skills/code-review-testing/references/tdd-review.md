# TDD examples and verification environments

Use the relevant examples to assess whether a test detects a concrete violation of the goal or core invariant.

## Choose the interface and assertion

- **Checkout.** Place an order through checkout and check the resulting confirmation. A spy on the payment client only establishes a call unless the call itself is the contract. A test that breaks after moving the payment code behind a helper can expose unnecessary coupling.
- **Creation and retrieval.** Create a user and fetch it through the supported lookup interface. Asserting that a SQL row exists can miss a broken lookup, wrong field mapping, or unreadable record. Inspect authoritative storage directly when its state is itself a guarantee, for example a durable commit condition.
- **Independent expectations.** For a cart with prices 8 and 13 and no discounts, assert a known total of 21. Computing the expectation with the production sum helper can repeat the same defect. Use a worked example, specification, or independently implemented reference.
- **Distinct regression coverage.** Start from a complete operation at a supported seam. Accepting a valid order and rejecting a declined payment protect different behavior. A series of tests asserting helper call order can all turn green even when the final order state is wrong. Prefer one meaningful scenario per test and assess new cases by the distinct behavior they make observable.
- **Regression sensitivity.** When test-first history exists, inspect why the test failed before the fix and what made it pass. A failure from missing setup or an unavailable dependency cannot establish sensitivity to the intended bug. For a new interface or unavailable baseline, trace a concrete faulty outcome to its assertion or use a suitable deterministic fault hook within the authorized review environment.

These examples adapt the behavior, seam, oracle, and incremental-slice guidance in the [TDD skill](https://github.com/mattpocock/skills/blob/main/skills/engineering/tdd/SKILL.md) and its [test examples](https://github.com/mattpocock/skills/blob/main/skills/engineering/tdd/tests.md).

## Use faithful substitutes

Keep the relevant production path real. Substitute an external API, database, filesystem, clock, or random source at a dependency boundary when the substitute can model the semantics being tested. Use deterministic pause or failure hooks to reach timing windows and keep real arbitration and cleanup logic in the path.

For example, inject a payment client that declines a charge and assert the resulting order state. For storage, inject a retriable error from the actual store interface and let the production retry run. Prefer a fake that implements explicit operations such as fetching and committing a manifest. A generic fake that infers test outcomes by inspecting arbitrary request shapes can reproduce the implementation's branching and lose independent value. Use a real backend to verify its transaction, conditional-write, or durability semantics. [TDD mocking guidance](https://github.com/mattpocock/skills/blob/main/skills/engineering/tdd/mocking.md)

## Match the environment to the invariant

- **In-process tests.** Use real domain logic through its supported interface. A deterministic clock or random source can expose expiration and retry behavior. For concurrency, pause at the exact contention or I/O boundary and assert the resulting state and effects.
- **Integration and restart tests.** Match the affected backend, runtime, and configuration. An in-memory store can check request handling. A real store and restart are needed when verifying durable replay or filesystem sync behavior. Check each authoritative store or replica whose state independently controls visibility, and assert what readers observe after reloading.
- **Version and configuration checks.** Exercise relevant old/new writers and readers, default/on/off paths, and old persisted inputs. Use repository-prescribed non-mutating generation checks where available. Record the versions and configuration that establish the claimed behavior.
- **CI, workload, and deployed checks.** Confirm the tested revision, environment, and specific scenario before crediting a result. Resource guarantees need assertions on the claimed limit at the right phase and workload. Use repository-required tooling and run the smallest check that can resolve the question.

For examples of a fixture bypassing a production transition or a test missing a specific failure interval, see [test evidence](../../code-review/references/execution-evidence.md#test-evidence).
