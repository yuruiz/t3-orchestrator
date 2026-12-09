# T3 Orchestrator

Multi-agent orchestration, shared project memory, and specialist code review for T3 Code—built as plain skills on Python's standard library + SQLite, with no custom provider setup.

## Architecture

```mermaid
flowchart LR
    User((User)) <--> Interactive

    Interactive -->|trivial| Direct[Handle Directly]
    Interactive -->|bounded| FastPath[Fast Path\n1 Builder / Helper]
    Interactive <-->|complex / parallel| Orch[Orchestrator]

    Orch --> Builder[Builder\ncode + local checks]
    Orch --> Reviewer[Reviewer + secondOpinion\nread-only cross-family]
    Orch --> Researcher[Researcher\nexternal sources]
    Orch --> Helper[Helper\nops / QA / benchmarks]
    Orch -.->|design fork| Arena[Arena\nblind design competition]

    Interactive & Orch <--> State[(state.sqlite3\nledger · inbox · locks)]
    Orch <-->|Dreaming| Memory[(memory.sqlite3\nL1–L4 · FTS5)]
    Builder & Reviewer & Researcher & Helper -.->|read-only| Memory
```

## Core Ideas

- **Keep the root thread clean.** `Interactive` stays responsive to the user; diffs, logs, and rework happen in workers or a background `Orchestrator`.
- **Escalate only when needed.** Trivial work stays direct, bounded work takes a zero-ledger **Fast Path**, and only parallel, high-risk, or long-running work starts the **Orchestrator** (which then owns all non-trivial routing).
- **Prompts judge; code enforces.** LLMs plan and review, while a local SQLite engine enforces `write_paths` locks, immutable review gates, a 2-round rework circuit breaker (`stop_loss`, unlocked only by a fresh human reply), and crash recovery.
- **Memory is a verifiable cache.** `t3-memory` separates fast online note capture from offline consolidation (**Dreaming**) into evidence-backed topic pages, committed atomically on `$settle`.
- **Cross-family rigor.** `arena` competes on pure design with a hidden rubric and blind cross-vendor judge before coding; `code-review` runs specialist dimensions, falsifies claims, and simplifies flawed mechanisms instead of piling on patches.

## Configure Harness & Models

Every role's harness (`providerInstanceId`), model, and reasoning options live in [`skills/t3-orchestrator/orchestration.json`](skills/t3-orchestrator/orchestration.json). Mix any harnesses available in T3 Code (e.g., `codex`, `claude`, `antigravity`) per role—or point all roles to a single harness:

```json
{
  "orchestrator": { "providerInstanceId": "codex", "model": "gpt-5.4", "options": { "reasoningEffort": "high" } },
  "workers": {
    "builder":    { "providerInstanceId": "codex", "model": "gpt-5.4", "options": { "reasoningEffort": "high" } },
    "reviewer":   { "providerInstanceId": "codex", "model": "gpt-5.4", "secondOpinion": { "providerInstanceId": "antigravity", "model": "gemini-2.5-pro" } },
    "researcher": { "providerInstanceId": "antigravity", "model": "gemini-2.5-pro", "options": { "thought_level": "high" } },
    "helper":     { "providerInstanceId": "codex", "model": "gpt-5.4", "options": { "reasoningEffort": "high" } }
  }
}
```

## Included Skills (`skills/`)

| Layer | Skills |
| --- | --- |
| **Orchestration (5)** | [`t3-orchestrator`](skills/t3-orchestrator/SKILL.md) · [`t3-memory`](skills/t3-memory/SKILL.md) · [`artifact`](skills/artifact/SKILL.md) · [`settle`](skills/settle/SKILL.md) · [`arena`](skills/arena/SKILL.md) |
| **Code Review (15)** | [`code-review`](skills/code-review/SKILL.md) + 12 specialists (`adversarial`, `breaking-changes`, `comments-docs`, `concurrency`, `context`, `correctness`, `deep-module`, `distributed`, `performance`, `simplicity`, `storage`, `testing`) · [`doc-review`](skills/doc-review/SKILL.md) · [`codebase-design`](skills/codebase-design/SKILL.md) |

## Quick Start

### Option A: Let Your Agent Deploy It

Paste this prompt into your T3 Code agent:

```text
Deploy https://github.com/yuruiz/t3-orchestrator for my local T3 Code environment:

1. Clone (or update) the repo to ~/.t3-orchestrator and symlink every directory under skills/* as siblings into my active agent skills directory (e.g., ~/.codex/skills, ~/.claude/skills, or my T3 provider's skills folder) without deleting existing skills.
2. Call orchestrator_capabilities (if available) to inspect my available T3 harnesses/providers and models, then update ~/.t3-orchestrator/skills/t3-orchestrator/orchestration.json with my chosen harness + model combination for orchestrator, builder, reviewer (+ cross-family secondOpinion if a second harness exists), researcher, and helper. Ask me first if my preferred harness/model pairs are unclear.
3. Ensure $HOME/artifact exists (or reuse my existing ARTIFACT_ROOT). Ask whether to enable orchestration globally (e.g., ~/.codex/AGENTS.md, ~/.claude/CLAUDE.md) or only for the current project (project AGENTS.md / CLAUDE.md), then idempotently inject ARTIFACT_ROOT and the block from skills/t3-orchestrator/references/bootstrap.md (between the t3-orchestration-default markers) into the chosen target(s) without clobbering existing rules.
4. Run python3 scripts/check_repo.py and the unit tests under skills/t3-orchestrator/tests and skills/t3-memory/tests, then summarize the installed paths and configured models.
```

### Option B: Manual Setup

```bash
git clone https://github.com/yuruiz/t3-orchestrator.git && cd t3-orchestrator
for d in skills/*/; do ln -sfn "$(pwd)/$d" "$HOME/.codex/skills/$(basename "$d")"; done
```

1. Customize each role's harness (`providerInstanceId`) + model combination in [`skills/t3-orchestrator/orchestration.json`](skills/t3-orchestrator/orchestration.json).
2. Add [`skills/t3-orchestrator/references/bootstrap.md`](skills/t3-orchestrator/references/bootstrap.md) and `ARTIFACT_ROOT=$HOME/artifact` to your global or project `AGENTS.md` / `CLAUDE.md`.
3. Verify locally:
   ```bash
   python3 -m unittest discover -s skills/t3-orchestrator/tests
   python3 -m unittest discover -s skills/t3-memory/tests
   python3 scripts/check_repo.py
   ```
