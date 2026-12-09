---
name: code-review-breaking-changes
description: Review large infrastructure-system changes for breaking external, operational, persistence, protocol, and upgrade compatibility changes. Use when a diff changes APIs, schemas, configuration, CLI behavior, on-disk state, network protocols, plugin boundaries, or deployment behavior.
disable-model-invocation: true
---

For each changed integration surface, identify supported consumers and version pairs. Check the relevant contracts:

- APIs, protocols, schemas, generated clients, status and error behavior, and plugin or sidecar boundaries.
- Configuration keys and defaults, environment variables, CLI, feature gates, deployment automation, observability, and runbooks.
- Durable metadata, files, indexes, logs, snapshots, backups, and migrations.

Trace old consumers of new output and new consumers of historical output, including mixed versions during rollout, restart, rollback, or downgrade. For intentional breaks, verify explicit support boundaries and the applicable versioning, migration, negotiation, default, or release-note requirements.

Use the [shared review format](../code-review/SKILL.md#deliver-the-review) for actionable findings. Identify the affected consumer and version, reachable transition, and smallest compatibility or migration remedy.
