---
name: artifact
description: Track, share, deliver, and reclaim files created during agent tasks.
---

# Artifact lifecycle

Use the `ARTIFACT_ROOT` declared in global `AGENTS.md` for all task artifacts, regardless of size. Run `python3 <skill-dir>/scripts/artifact.py --root <ARTIFACT_ROOT> <command>` with Python 3.8 or newer. Verify the path and any required mount before writing. If the root is unset, unavailable, or unwritable, defer artifact work and report why.

1. **Start.** Reuse the coordinator's project and task IDs across agents and sessions. Give each agent its own run under `<root>/<project>/<task>/scratch/<run-id>/`.
2. **Register.** Save intermediate files needed for handoff, acceptance, or reproduction in `evidence/`. Publish requested, verified deliverables as versions in `outputs/`. Keep a task manifest with artifact IDs, relative paths, producer runs, checksums, status, and dependencies.
3. **Share.** Pass artifact IDs to consumers. Hold inputs while using them and record dependencies that outlive the run. For cross-host transfers, send the file and checksum metadata through an authorized channel. Release the source hold after verified receipt.
4. **Close.** Link the selected deliverables. Finish after writers stop, or freeze the run if it needs to resume. Preview and verify cleanup of finished scratch and unreferenced evidence whose purpose has ended. Preserve pre-existing files. Delete published outputs only with explicit user authorization. Report anything blocked from cleanup.
