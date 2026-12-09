# T3 Orchestrator

A skill-based multi-agent orchestration framework and specialist code-review suite for T3 Code, built to run directly on standard T3 providers without custom provider binaries or wrapper homes.

## What's Included

### Orchestration Suite (`skills/`)

| Skill | Purpose |
| --- | --- |
| [`t3-orchestrator`](skills/t3-orchestrator/SKILL.md) | Interactive → Fast Path / Orchestrator → Worker (`Builder`, `Reviewer`, `Researcher`, `Helper`) scheduling, SQLite workflow ledger & inbox (`state.py` / `workflow.py`), `write_paths` locking, stop-loss circuit breaker, and settlement lifecycle. |
| [`t3-memory`](skills/t3-memory/SKILL.md) | Shared cross-session & cross-worktree project memory in `$ARTIFACT_ROOT/<project>/memory.sqlite3` with hybrid FTS5 search, L1–L4 layering, and Dreaming consolidation. |
| [`artifact`](skills/artifact/SKILL.md) | Task-scoped artifact registry (`artifact.py`) for scratch runs, evidence handoffs, versioned outputs, and cleanup. |
| [`settle`](skills/settle/SKILL.md) | Explicit `$settle` command to archive the workflow ledger, clear maintenance wakes, and settle the current T3 Thread. |
| [`arena`](skills/arena/SKILL.md) | Lightweight cross-family design competition (`Fan out → Blind cross-judge → Pick → First-principles graft`) for high-uncertainty architecture/protocol decisions. |

### Code Review Suite (`skills/`)

| Skill | Purpose |
| --- | --- |
| [`code-review`](skills/code-review/SKILL.md) | Multi-dimension infrastructure code review with falsification verification, shared-mechanism clustering, and structural synthesis. |
| `code-review-*` (12 specialists) | `adversarial`, `breaking-changes`, `comments-docs`, `concurrency`, `context`, `correctness`, `deep-module`, `distributed`, `performance`, `simplicity`, `storage`, `testing`. |
| [`doc-review`](skills/doc-review/SKILL.md) | Communication-quality review for technical docs, RFCs, and design specs. |
| [`codebase-design`](skills/codebase-design/SKILL.md) | Deep-module design vocabulary referenced by `code-review-deep-module`. |

## Quick Start

### 1. Install the skills

Symlink or copy every directory under `skills/` into your agent's skills directory (for example `~/.codex/skills/`, `~/.claude/skills/`, or your T3 Code provider's skills folder):

```bash
for d in skills/*/; do
  ln -sfn "$(pwd)/$d" "$HOME/.codex/skills/$(basename "$d")"
done
```

Keep all sibling skill directories in the same parent folder so relative references (e.g., `settle` → `t3-orchestrator` → `t3-memory`, and `code-review` → `code-review-*`) resolve cleanly.

### 2. Configure providers & models

Edit [`skills/t3-orchestrator/orchestration.json`](skills/t3-orchestrator/orchestration.json) to match the `providerInstanceId` and `model` values reported by `orchestrator_capabilities` in your T3 Code environment (defaults use standard `codex` and `antigravity` providers).

### 3. Enable default Interactive routing & `ARTIFACT_ROOT`

Add the workflow snippet from [`skills/t3-orchestrator/references/bootstrap.md`](skills/t3-orchestrator/references/bootstrap.md) and your `ARTIFACT_ROOT` path (e.g., `ARTIFACT_ROOT=$HOME/artifact`) to your global `AGENTS.md` / `CLAUDE.md`.

## Verification

Run the built-in unit tests (Python 3.8+, standard library only):

```bash
python3 -m unittest discover -s skills/t3-orchestrator/tests -v
python3 -m unittest discover -s skills/t3-memory/tests -v
```

Run the repository integrity check:

```bash
python3 scripts/check_repo.py
```
