# Local store

## Run the CLI

Run `scripts/memory.py` with Python 3.8+ and the standard-library SQLite module (FTS5 enabled). Send exactly one JSON request object on stdin per invocation. Use a local filesystem outside project worktrees for the memory database.

On success, exit status is `0` and stdout contains one JSON response. A request or storage error returns exit status `1` and `{"error":"message"}` on stderr. Invalid CLI flags return exit status `2` with a usage message on stderr.

Replace `/path/to/t3-memory` with the actual skill path and `my-project` with the current project's `artifact_project`:

```sh
export ARTIFACT_ROOT="$HOME/artifact"
python3 /path/to/t3-memory/scripts/memory.py <<'JSON'
{"action":"index","artifact_project":"my-project"}
JSON
```

## Storage location

Use the same `ARTIFACT_ROOT` and `artifact_project` used for the project's task artifacts. The CLI opens `$ARTIFACT_ROOT/<artifact_project>/memory.sqlite3`. All worktrees of the same project share this file.

- Read actions (`index`, `topics`, `list`, `search`, `get`, `audit`) open the database read-only and return empty results if the database does not exist yet.
- Write actions (`note`, `revise`) create the project directory and database on first write, maintain the FTS5 index atomically in the same transaction, enforce rollback journal mode (not WAL) to preserve cross-database atomic archiving with `t3-orchestrator`, and automatically upgrade legacy databases on first write.

## Memory operations

### Common request fields

| Field | Type and constraints |
| --- | --- |
| `action` | String. Read/recall: `index`, `topics`, `list`, `search`, `get`. Capture: `note`. Maintenance/Dreaming: `audit`, `revise`. |
| `artifact_project` | Artifact project name matching `[a-z0-9][a-z0-9._-]{0,127}`. |

### Daily read and capture

| Action | Additional required fields | Optional fields and defaults | Successful response |
| --- | --- | --- | --- |
| `index` | None | `max_entries` (`1..100`, default `24`), `max_chars` (`200..32000`, default `4000`) | Budget-bounded L4 directory: `entries` (`id`, `revision`, `kind`, `title`, `topic`, `pinned` for verified project `pinned` entries first, then verified project `page`s), `truncated`, `total_eligible`, and `counts`. |
| `topics` | None | `include_retired` (bool, default `false`) | `topics` grouped by topic with counts (`total`, `pages`, `notes`, `verified`, `candidates`, `pinned`, `latest_written_at`). |
| `list` | None | `kind`, `status`, `include_retired` (`false`), `topic`, `tag`, `scope`, `pinned`, `limit` (`1..100`, default `20`), `offset` (`0..100000`, default `0`) | Compact metadata `entries` (no `body`/`sources`), `total`, `has_more`. Excludes `retired` unless `status: "retired"` or `include_retired: true`. |
| `search` | `query` (nonblank string, <= 240 chars) | `kind`, `status`, `include_retired` (`false`), `topic`, `tag`, `scope`, `limit` (`1..50`, default `10`) | `entries` (full current entries). Uses FTS5 + BM25 over `title`/`topic`/`tags`/`body` with English prefix and CJK bigram tokenization, field weights (`title`/`topic`/`tags` > `body`), layer weighting (`verified page` > `verified note` > `candidate`), AND-first with OR and substring fallbacks. |
| `get` | `id` | `revision` (positive integer or `null` for current) | `entry` (full entry or `null`), `linked_entries` (resolved outgoing link targets with `missing` flag), and `backlinks` (active entries linking to this `id`). |
| `note` | `title`, `topic`, `body`, `sources` (plus `applies_to` for non-project scopes) | `id` (generated if omitted), `kind` (`"note"` or `"page"`, default `"note"`), `scope` (default `"project"`), `applies_to` (`""`), `tags` (`[]`), `links` (`[]`). For `kind: "page"`, optional `status` (`"candidate"` or `"verified"`, default `"candidate"`) and `pinned` (`false`). | `entry` at revision `1`. Regular `note` entries always start as `status: "candidate"` and `pinned: false`. Matching retry on an existing `id` returns current revision with `reused: true`. |

### Maintenance and Dreaming

| Action | Additional required fields | Optional fields and defaults | Successful response |
| --- | --- | --- | --- |
| `audit` | None | `stale_days` (`1..3650`, default `30`), `verified_stale_days` (`1..3650`, default `180`), `max_index_entries` (`24`), `max_index_chars` (`4000`), `limit` (`1..100`, default `20`) | Health report: `counts`, `pending_candidates`, `topic_clusters` (>= 3 active notes without a verified page), `broken_links` (missing or retired targets, with `superseded_by`), `stale_entries` (old candidates and commit/worktree entries), `stale_verified_entries` (old verified project/environment entries), `unlinked_verified_notes`, `retired_without_reason`, and `index_budget`. |
| `revise` | `id`, `expected_revision` (positive integer from latest read/write) | Any mutable entry fields to change. Omitted fields keep their values. | `entry` at `revision + 1`. |

### Entry fields and response JSON

String limits apply before trimming whitespace. Positive revision numbers fit in a signed 64-bit integer.

| Field | Type and constraints |
| --- | --- |
| `id` | Nonblank string, at most 160 characters. |
| `kind` | String. `"note"` (L2 atomic note, default) or `"page"` (L3 synthesized topic map). |
| `title` | Nonblank string, at most 240 characters. |
| `topic` | Nonblank string, at most 160 characters. |
| `body` | Nonblank string, at most 12,000 characters. |
| `scope` | String. `"project"` (default), `"commit"`, `"worktree"`, or `"environment"`. |
| `applies_to` | String, at most 1000 characters. Required nonblank when `scope` is not `"project"`. |
| `tags` | Array of 0–16 nonblank strings, each <= 64 chars (deduplicated case-insensitively). Default `[]`. |
| `links` | Array of 0–32 nonblank entry IDs, each <= 160 chars (deduplicated; self-links disallowed). Default `[]`. |
| `sources` | Array of 1–24 nonblank strings, each <= 2048 chars (L1 evidence pointers such as Thread links, commits, PRs, or artifacts). |
| `status` | String. `"candidate"`, `"verified"`, or `"retired"`. |
| `pinned` | Boolean. `true` requires `status: "verified"` and `scope: "project"`. |
| `superseded_by` | Optional entry ID (`null` unless `status: "retired"`; cannot equal `id`). |
| `retire_reason` | Optional nonblank string <= 500 chars (`null` unless `status: "retired"`). |
| `revision` | Positive integer assigned by the store. |
| `written_at` | UTC timestamp string in `YYYY-MM-DD HH:MM:SS` format, assigned by the store. |

`revise` can update `kind`, `title`, `topic`, `body`, `scope`, `applies_to`, `tags`, `links`, `sources`, `status`, `pinned`, `superseded_by`, and `retire_reason`. When retiring a pinned entry, also pass `"pinned": false`. Moving a retired entry back to `candidate` or `verified` automatically clears `retire_reason` and `superseded_by` unless explicitly specified.

### Examples

Record a low-friction L2 note:

```json
{
  "action": "note",
  "artifact_project": "my-project",
  "id": "dev-container-tests",
  "title": "Run tests in the development container",
  "topic": "testing",
  "body": "Run this repository's test commands inside the development container rather than the host.",
  "scope": "project",
  "tags": ["container", "testing"],
  "sources": ["artifact:container-test-report"]
}
```

Search with filters (supports multi-keyword, reordered terms, and Chinese/English):

```json
{
  "action": "search",
  "artifact_project": "my-project",
  "query": "container 测试",
  "topic": "testing",
  "limit": 5
}
```

Inspect an entry along with its outgoing links and incoming backlinks:

```json
{
  "action": "get",
  "artifact_project": "my-project",
  "id": "testing-map"
}
```

Run a Dreaming health check:

```json
{
  "action": "audit",
  "artifact_project": "my-project",
  "stale_days": 30
}
```

Synthesize a verified L3 page and retire an absorbed note:

```json
{
  "action": "note",
  "artifact_project": "my-project",
  "id": "testing-map",
  "kind": "page",
  "title": "Testing and build environment map",
  "topic": "testing",
  "body": "All Go/C++ tests run in the dev container using the shared build cache. See linked notes for cache setup.",
  "scope": "project",
  "tags": ["container", "testing", "cache"],
  "links": ["shared-build-cache-setup"],
  "sources": ["artifact:container-test-report"],
  "status": "verified"
}
```

```json
{
  "action": "revise",
  "artifact_project": "my-project",
  "id": "dev-container-tests",
  "expected_revision": 1,
  "status": "retired",
  "pinned": false,
  "superseded_by": "testing-map",
  "retire_reason": "Consolidated into testing-map page"
}
```
