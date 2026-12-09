# T3 Orchestrator

A skill-based multi-agent orchestration framework, cross-session project memory system, and specialist code-review suite for T3 Code.

It runs directly on standard T3 Code providers (`codex`, `antigravity`, etc.) with zero third-party Python dependencies (Python 3.8+ standard library + SQLite) and no custom provider binaries or wrapper homes required.

---

## Why This Exists

Running a single coding agent on non-trivial infrastructure work breaks down in predictable ways:

- **Context pollution & blocked UX**: long build logs, diff inspections, and multi-round rework crowd out the user-facing conversation and freeze responsiveness.
- **Uncoordinated concurrency**: parallel agents overwrite each other's files or test against shifting working trees.
- **Runaway rework loops**: when a design premise is flawed, agents silently stack workarounds round after round instead of stopping and asking the human to simplify.
- **Amnesia across worktrees and sessions**: engineering constraints, pitfalls, and verified decisions get rediscovered from scratch—or degrade into stale prose blobs with no evidence trail.
- **Shallow single-pass reviews**: one holistic review pass misses subtle concurrency, storage, or distributed invariants and defaults to point-patching symptoms instead of fixing shared root mechanisms.

T3 Orchestrator addresses each of these structurally rather than relying on longer prompts.

---

## Core Design Philosophy

1. **Separate user responsiveness from execution depth.**
   The user-facing root thread (**Interactive**) stays light, clean, and always responsive. Heavy execution, multi-step verification, and rework loops move into delegated Workers or a dedicated background **Orchestrator**.
2. **Proportional escalation, not one-size-fits-all overhead.**
   Routing scales with coordination and risk complexity, not raw file count: trivial work stays **Direct**, bounded cohesive work uses the zero-ledger **Fast Path**, and only genuinely multi-track, high-risk, or long-running work activates the **Full Orchestrator**.
3. **Prompts handle judgment; deterministic state machines enforce invariants.**
   LLMs decide *what* to build, review, or replan; a deterministic Python + SQLite kernel (`state.py`, `workflow.py`, `workflow_store.py`) enforces optimistic concurrency, write-path locking, review gates, upstream failure propagation, rework caps, and generation fencing.
4. **Write-ahead durable coordination.**
   T3 Code delivers wakeups and execution receipts, while local SQLite persists intent *before* external calls (`prepare_attempt`, `launch_prepared`, `queue`). Sessions can compact, crash, or restart and recover cleanly from receipts and the durable ledger.
5. **Memory is a verifiable cache, not ground truth.**
   `t3-memory` requires L1 primary evidence pointers (`sources`) on every entry, separates low-friction online capture (L2 notes) from offline consolidation ("Dreaming" into L3 topic pages), and commits curated knowledge atomically at workflow settlement.
6. **Cross-family adversarial rigor for high-stakes design and review.**
   High-uncertainty design forks go through `arena` (parallel cross-family proposals + blind cross-vendor judging + first-principles grafting). Code review splits across 12 specialist dimensions, falsifies candidates, clusters findings by shared mechanism, and prefers removing flawed mechanisms over stacking patches.

---

## System Architecture

### Three-Tier Topology

```mermaid
flowchart TB
    User["Human User"] <--> Interactive["Interactive (User-Facing Root Thread)"]

    Interactive -->|"Trivial Q&A / tiny edit"| Direct["Handle Directly"]
    Interactive -->|"Bounded task (no Orchestrator bound)"| FastPath["Fast Path (1 Builder / Helper, optional 1 Reviewer)"]
    Interactive <-->|"request / control / notice via SQLite inbox + route"| Orch["Orchestrator (Durable Coordinator)"]

    subgraph Workers["Delegated Execution Workers"]
        Builder["Builder (code + local checks)"]
        Reviewer["Reviewer + Cross-Family secondOpinion (read-only)"]
        Researcher["Researcher (external primary sources)"]
        Helper["Helper (ops, QA/staging, benchmarks)"]
        Arena["Arena (blind cross-family design competition)"]
    end

    Orch --> Builder
    Orch --> Reviewer
    Orch --> Researcher
    Orch --> Helper
    Orch -.->|"High-uncertainty design fork"| Arena
    Arena -.->|"final-design.md"| Builder

    subgraph Store["Local Durable Store ($ARTIFACT_ROOT/&lt;artifact_project&gt;/)"]
        StateDB[("state.sqlite3\nroute · ledger · inbox · archives")]
        MemDB[("memory.sqlite3\nL2 notes · L3 pages · FTS5")]
        ArtDir["&lt;task&gt;/\nscratch/ · evidence/ · outputs/"]
    end

    Interactive <-->|"owns route; reads ledger"| StateDB
    Orch <-->|"owns ledger; drains inbox"| StateDB
    Orch <-->|"curates & Dreams (read/write)"| MemDB
    Interactive <-->|"recall & candidate notes"| MemDB
    Workers -.->|"read-only recall"| MemDB
    Workers <-->|"versioned handoffs"| ArtDir
```

### Routing & Escalation Matrix

| Path | When to Use | Durable State | Active-Orchestrator Rule |
| --- | --- | --- | --- |
| **Direct** | Lightweight Q&A, quick lookups, status checks, or trivial single-turn edits needing no worktree, build, or test run. | None | Allowed only for lightweight Q&A, ledger reads, PR linking/watching, and control routing. |
| **Fast Path** *(default)* | Bounded cohesive changes (even across a few files/crates plus tests, docs, commit/PR) or single operational tasks when **no Orchestrator exists** in the thread. | None (`state.sqlite3` unused) | **Disabled** once an Orchestrator is bound. |
| **Full Orchestrator** | Concurrent writers needing `write_paths` locks, parallel multi-track DAGs, high-risk core/concurrency/storage/migration/security reviews, benchmarks/long-running tasks, or sustained multi-turn recovery. | `state.sqlite3` + `memory.sqlite3` | Single execution authority: Interactive routes all non-trivial execution, review, and investigation through the bound Orchestrator. |

> **Hard single-authority invariant:** Once an Orchestrator exists for a thread, Interactive never runs heavy commands or spawns competing subagents/Fast Path workers. Every substantial request—including independent code review of Orchestrator-coordinated changes—routes through the Orchestrator's inbox so state and scheduling never diverge.

### Role Responsibilities

| Role | T3 `role` | Scope & Boundary |
| --- | --- | --- |
| **Interactive** | Root thread | User communication, project/worktree confirmation (`t3_worktree_handoff` if on primary checkout), routing, decision handback, and `$settle`. Owns `route`. |
| **Orchestrator** | Coordinator | Plans task DAGs, enforces isolation and review gates, supervises deadlines/retries, runs `arena` on design forks, owns `ledger`, and curates `t3-memory` (Dreaming). Never edits repo source directly. |
| **Builder** | `implementation` | Implements changes within assigned worktree and `write_paths`, maps blast radius first, follows a minimal-sufficient ladder, runs focused local checks, and reports verbatim check evidence plus `Skipped / unchecked` and `Residual risk`. |
| **Reviewer** | `design` / `review` | Read-only repo inspection + independent design or review against an immutable commit/artifact `subject`. May run scoped checks or scratch repros under `/tmp/` or `$ARTIFACT_ROOT/`. Supports cross-family `secondOpinion`. |
| **Researcher** | `research` | External primary-source investigation distinguishing verified facts from inferences. |
| **Helper** | `general` | Dedicated operational tasks chained after `Builder`: deployments, QA/staging pipelines, cluster/integration checks, sustained benchmarks, and stand-alone test suites. |

---

## Durable Workflow Engine & Structural Guardrails

All coordination state for a project lives under `$ARTIFACT_ROOT/<artifact_project>/` outside project Git worktrees so every worktree of the same project shares one durable state and memory database:

```text
$ARTIFACT_ROOT/<artifact_project>/
├── state.sqlite3          # route, ledger, prioritized inbox, archived summaries (rollback journal)
├── memory.sqlite3         # shared L2/L3 project memory + FTS5 index (rollback journal)
└── <task-id>/
    ├── manifest.json      # artifact IDs, producer runs, checksums, dependencies
    ├── scratch/<run-id>/  # per-agent temporary files (reclaimed on close)
    ├── evidence/          # intermediate handoff, acceptance, and reproduction files
    └── outputs/           # versioned, verified deliverables
```

### Key Mechanically Enforced Invariants

1. **Split State Ownership & Optimistic Concurrency**
   - State is keyed by `(workflow_id = interactive_thread_id, generation)`.
   - Interactive owns the `route` slot; Orchestrator owns the `ledger` slot (each bounded to 256 KiB, pushing bulky logs into `artifact`).
   - Every `put` checks `expected_revision` and—for `ledger`—the read `inbox_watermark`. Any concurrent arrival forces a reload before committing state transitions alongside `consumed_messages`.
2. **Prioritized Control Inbox**
   - Typed JSON envelopes (`version: 1`): `request`, `assignment`, `result`, `notice`, and `control` (`answer`, `amend`, `pause`, `resume`, `cancel`).
   - `t3_workflow_inbox(action: "list")` always sorts `pause`, `resume`, `cancel`, and `amend` controls ahead of normal messages while preserving FIFO order within each priority tier.
3. **Write-Ahead Intent & Idempotent Recovery**
   - Both Interactive (`launch_prepared`, `queue`) and Orchestrator (`prepare_attempt`) persist intent with a stable `client_request_id` / `message_id` *before* calling T3.
   - After a crash or session restart, reloading state immediately surfaces unconfirmed dispatches so existing T3 runs are adopted rather than duplicated.
4. **Workspace-Scoped `write_paths` Locking & Dependency Propagation**
   - `prepare_attempt` rejects overlapping `write_paths` against any active writer (`dispatching`, `running`, `awaiting_acceptance`) in the same effective workspace.
   - When an upstream task becomes `failed`, `blocked`, or `cancelled`, pending downstream dependents automatically transition to `blocked` (`upstream_blocked_by`)—and automatically unblock if the upstream recovers or is replanned out.
5. **Immutable Review Gating (`register_review_group`)**
   - Tasks with `require_review: true` deliver an immutable `subject` (full Git commit SHA or versioned artifact).
   - For high-risk changes or disputed reviews, Orchestrator registers all reviewer task IDs—including cross-family `workers.reviewer.secondOpinion`—via `register_review_group` before launching; `accept_task` rejects acceptance until every member approves that exact `subject`.
6. **Rework Circuit Breaker (`stop_loss`) with Human-Timestamp Proof**
   - `workflow.py` caps automatic rework at **2 rounds** (and Orchestrator trips earlier on regressions of a prior fix, the same mechanism failing 2 consecutive rounds, layered workarounds, or >30% diff growth).
   - Tripping emits `notice(status: "needs_input", stop_loss: true, created_at: ...)`, locking the task in `awaiting_user_direction`.
   - `workflow.py` **mechanically blocks** `reopen_task` and `resume` until an `answer` control arrives with `user_reply: {"message_id": "...", "timestamp": "..."}` copied from a genuine human message strictly newer than `created_at`. Interactive cannot self-authorize around a stop-loss.
7. **Soft-Timeout Scope Splits**
   - Routine `builder` and `researcher` attempts carry a ~25-minute soft deadline backed by a one-shot T3 reminder.
   - If overdue without entering final checks/wrap-up, Orchestrator cancels the worker, preserves partial commits/artifacts, and replans into narrower slices instead of letting a run spin indefinitely.
8. **Two-Phase Settlement & Generation Fencing (`settle`)**
   - Idle maintenance wakes or explicit `$settle` run `claim` (10-minute lease) → memory Dreaming → `finish`.
   - `finish` verifies no pending inbox/outbox/active work remains, writes new curated memory entries into `memory.sqlite3` and the archive summary into `state.sqlite3` **in a single cross-database SQLite transaction** (enforced via rollback journal mode), deletes scheduled maintenance wakes, and closes the generation.
   - Reopening the thread later starts generation `N + 1`, fencing all stale messages and timers from closed generations.

### Task & Stop-Loss State Machine

```mermaid
stateDiagram-v2
    [*] --> pending : plan_task
    pending --> blocked : upstream failed / blocked / cancelled
    blocked --> pending : upstream recovered / replanned
    blocked --> cancelled : cancel_blocked_task (upstream terminal)

    pending --> dispatching : prepare_attempt (write_paths lock)
    dispatching --> running : dispatch_receipt
    running --> awaiting_acceptance : Worker result (delivered)
    running --> failed : close_attempt (failed)
    running --> cancelled : close_attempt (cancelled / soft timeout)

    awaiting_acceptance --> accepted : accept_task (all review_group approved)
    awaiting_acceptance --> pending : reopen_task(rework, round <= 2)
    awaiting_acceptance --> awaiting_user_direction : stop_loss notice (round > 2 or structural trigger)
    awaiting_user_direction --> pending : control(answer) with fresh human user_reply > created_at

    failed --> pending : reopen_task(retry, budget = 1)
    cancelled --> pending : reopen_task(rework / scope split)
```

---

## Project Memory (`t3-memory`) & Dreaming

`t3-memory` gives all sessions and worktrees of a repository a shared, searchable SQLite store (`memory.sqlite3`) built around four strict layers:

```mermaid
flowchart LR
    L1["L1: Primary Evidence\n(T3 Threads · Git Commits · PRs · Artifacts)"]
    L2["L2: Atomic Notes\n(status: candidate · fast online capture)"]
    Dream["Offline Dreaming\n(audit → verify vs L1 → synthesize → retire)"]
    L3["L3: Topic Pages\n(status: verified · compressed maps + backlinks)"]
    L4["L4: Top Index\n(budgeted pinned rules + verified page directory)"]

    L1 -->|"cited via sources[]"| L2
    L2 -->|"at settlement / candidates >= 5"| Dream
    L1 -.->|"verified against"| Dream
    Dream --> L3
    L3 --> L4
```

- **Map first, then narrow**: agents read the budgeted L4 `index` first, browse `topics` / `list`, run hybrid FTS5 + BM25 `search` (English prefix + CJK bigram tokenization, weighted by field and verification layer), and call `get` for full bodies, `sources`, outgoing `linked_entries`, and incoming `backlinks`.
- **Clear write boundary**: Execution Workers use `t3-memory` **read-only** and return durable findings with evidence in their `result`. Orchestrator owns verification, L3 synthesis, pinning, and retirement—and prefers encoding recurring pitfalls directly into repository code/types/lint/tests over accumulating prose rules.
- **Health auditing (`audit`)**: automatically surfaces pending candidates, `topic_clusters` (≥3 active notes without a verified page), broken links to missing/retired entries (with `superseded_by` hints), stale entries, and index-budget overflows.

---

## Cross-Family Design (`arena`) & Specialist Code Review (`code-review`)

### Arena: Design Competition Without Multi-Worktree Churn

When Orchestrator encounters a high-uncertainty architecture, storage format, concurrency, protocol, or one-way-door API fork, it invokes [`arena`](skills/arena/SKILL.md) **before** dispatching `Builder`:

1. **Frame**: define the exact design deliverable (data shapes, state transitions, boundaries, failure paths) and a 3–6 criterion scoring rubric—**withheld from candidates** so they optimize for the problem rather than gaming criteria.
2. **Fan Out**: run 2–3 parallel read-only candidates across distinct model families writing pure design artifacts under `$ARTIFACT_ROOT/<project>/arena/<slug>/candidate-<n>.md` (no extra worktrees or code compilation).
3. **Blind Cross-Judge**: invoke 1 read-only judge from a vendor different from the Orchestrator, passing only sanitized labels (`candidate-1`, `candidate-2`, ...) and the hidden rubric.
4. **Pick & Graft**: pick the safest maintainable base shape, manually fold 1–2 standout ideas from losing proposals into `final-design.md` from first principles, and hand it to `Builder` (or escalate product/scope forks to Interactive).

### Code Review Suite: Falsification & Structural Synthesis

[`code-review`](skills/code-review/SKILL.md) coordinates 12 specialist review dimensions (`correctness`, `concurrency`, `storage`, `distributed`, `performance`, `breaking-changes`, `adversarial`, `testing`, `deep-module`, `simplicity`, `context`, `comments-docs`) plus [`doc-review`](skills/doc-review/SKILL.md) and [`codebase-design`](skills/codebase-design/SKILL.md):

- **Falsification-first verification**: every candidate defect must survive a falsification check against actual callers, locks, and invariants before it is reported.
- **Baseline attribution**: every finding is tagged as `directly introduced`, `regression of prior fix` (tracked across multi-round incremental diffs), or `newly exposed pre-existing debt`.
- **Mechanical clustering & structural synthesis gate**: before finalizing, findings are grouped by shared newly introduced state/flags, lock/protocol boundaries, and a counterfactual deletion test. When ≥2 findings share a mechanism, a prior fix regressed, or a disproportionate invariant break appears, a mandatory post-aggregation synthesis pass (`code-review-simplicity`) evaluates removing or simplifying the flawed mechanism instead of recommending additive point patches.
- **Globally numbered, actionable delivery**: every report emits one global sequence (`1..N`) across structural clusters, blocking findings, and non-blocking items, anchored by an explicit `Assumed workload:` baseline, independent testing assessment, and optional `Lean estimate`.

---

## Repository Layout & Skill Index

All 20 skills live as sibling directories under [`skills/`](skills/) so every relative cross-skill link resolves out of the box:

### Orchestration Suite (5 skills)

| Skill | Highlights |
| --- | --- |
| [`t3-orchestrator`](skills/t3-orchestrator/SKILL.md) | 6 role references, protocol/inbox/state/recovery/settlement specs, `orchestration.json`, deterministic Python+SQLite engine (`protocol.py`, `state.py`, `workflow.py`, `workflow_store.py`), and unit tests. |
| [`t3-memory`](skills/t3-memory/SKILL.md) | SQLite + FTS5 local memory store (`memory.py`), L1–L4 specification, Dreaming audit, and unit tests. |
| [`artifact`](skills/artifact/SKILL.md) | Task-scoped artifact registry (`artifact.py`) managing `scratch/`, `evidence/`, `outputs/`, manifests, holds, and cleanup. |
| [`settle`](skills/settle/SKILL.md) | Explicit `$settle` command coordinating Orchestrator archive, wake cleanup, and `t3_thread_organize(action: "settle")`. |
| [`arena`](skills/arena/SKILL.md) | Cross-family design competition (`Frame → Fan Out → Blind Cross-Judge → Pick & Graft → Handoff`). |

### Code Review Suite (15 skills)

| Skill | Focus |
| --- | --- |
| [`code-review`](skills/code-review/SKILL.md) | Main orchestration workflow, [execution evidence](skills/code-review/references/execution-evidence.md), and [finding verification](skills/code-review/references/finding-verification.md). |
| [`code-review-correctness`](skills/code-review-correctness/SKILL.md) | Core logic, state transitions, invariants, edge cases, and error paths. |
| [`code-review-concurrency`](skills/code-review-concurrency/SKILL.md) | Locks, atomics, ordering, cancellation, deadlocks, and data races. |
| [`code-review-storage`](skills/code-review-storage/SKILL.md) | Persistence, crash consistency, durability, WAL/compaction, and file formats. |
| [`code-review-distributed`](skills/code-review-distributed/SKILL.md) | RPC/wire semantics, idempotency, retries, consensus, and partial failures. |
| [`code-review-performance`](skills/code-review-performance/SKILL.md) | Latency, throughput, allocations, I/O amplification, and resource bounds. |
| [`code-review-breaking-changes`](skills/code-review-breaking-changes/SKILL.md) | Wire/storage/API/CLI/config compatibility and upgrade/rollback safety. |
| [`code-review-adversarial`](skills/code-review-adversarial/SKILL.md) | Trust boundaries, malformed inputs, DoS, and security invariants. |
| [`code-review-testing`](skills/code-review-testing/SKILL.md) | Independent test coverage, behavior oracles, and [TDD review guidance](skills/code-review-testing/references/tdd-review.md). |
| [`code-review-deep-module`](skills/code-review-deep-module/SKILL.md) | Module boundaries, shallow wrappers, and information hiding (paired with [`codebase-design`](skills/codebase-design/SKILL.md)). |
| [`code-review-simplicity`](skills/code-review-simplicity/SKILL.md) | Structural simplification, dead-weight removal, and post-aggregation root-cause synthesis. |
| [`code-review-context`](skills/code-review-context/SKILL.md) | Cross-module caller/consumer impact and repository convention alignment. |
| [`code-review-comments-docs`](skills/code-review-comments-docs/SKILL.md) | Code comments, docstrings, and code-linked documentation accuracy. |
| [`doc-review`](skills/doc-review/SKILL.md) | Purpose, audience, framing, and reasoning review for design docs and RFCs. |
| [`codebase-design`](skills/codebase-design/SKILL.md) | Shared vocabulary for deep modules ([`DEEPENING.md`](skills/codebase-design/DEEPENING.md), [`DESIGN-IT-TWICE.md`](skills/codebase-design/DESIGN-IT-TWICE.md)). |

---

## Quick Start

### 1. Install the skills

Symlink or copy every directory under `skills/` into your agent's skills directory (for example `~/.codex/skills/`, `~/.claude/skills/`, or your T3 Code provider's skills folder):

```bash
git clone https://github.com/yuruiz/t3-orchestrator.git
cd t3-orchestrator

for d in skills/*/; do
  ln -sfn "$(pwd)/$d" "$HOME/.codex/skills/$(basename "$d")"
done
```

Keep all 20 skill folders as siblings under the same parent directory so relative references (`settle` → `t3-orchestrator` → `t3-memory`, and `code-review` → specialists) resolve directly.

### 2. Configure providers & models

Edit [`skills/t3-orchestrator/orchestration.json`](skills/t3-orchestrator/orchestration.json) to match the `providerInstanceId` and `model` names returned by `orchestrator_capabilities` in your T3 Code setup:

- Default profiles use standard `codex` and `antigravity` providers (swap in any provider/model pair supported by your T3 Code environment—including single-vendor setups if you don't need cross-family `secondOpinion`).
- No custom provider binaries, wrapper scripts, or per-role config homes are required; worker briefs explicitly pass each role's reference doc.

### 3. Enable Interactive routing & `ARTIFACT_ROOT`

Copy the standing workflow block from [`skills/t3-orchestrator/references/bootstrap.md`](skills/t3-orchestrator/references/bootstrap.md) into your global `AGENTS.md` / `CLAUDE.md`, and declare a local `ARTIFACT_ROOT` outside your Git checkouts (for example `ARTIFACT_ROOT=$HOME/artifact`).

---

## Verification

Run the built-in unit tests (Python 3.8+, standard library only):

```bash
python3 -m unittest discover -s skills/t3-orchestrator/tests -v
python3 -m unittest discover -s skills/t3-memory/tests -v
```

Run the repository integrity and link check:

```bash
python3 scripts/check_repo.py
```
