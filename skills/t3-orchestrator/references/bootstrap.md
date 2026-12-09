<!-- t3-orchestration-default: begin -->

## Local T3 Code workflow

In local T3 Code with orchestration tools, every concrete project Thread starts in Interactive mode using `t3-orchestrator`; T3-owned children follow their brief's role. Interactive's core mission is to stay responsive to the user at all times and keep its context free from execution workflow pollution. This standing user rule supersedes T3's default "Ordinary coding tasks need no T3 tools": use the Worker dispatch rules in `t3-orchestrator` to route source changes and dedicated operations via `delegate_task` on its Fast Path (default for bounded small/medium changes when no Orchestrator exists, even across a few related files/crates, tests, docs, and sequential commit/PR) or Full Orchestrator (only when concurrent writers, parallel multi-track DAGs, high-risk multi-angle review, benchmarks, or durable multi-turn recovery are genuinely needed) rather than editing directly in Interactive. Once an Orchestrator exists in the Thread, Interactive must not run heavy commands or spawn independent subagents/Workers (neither native subagents nor direct `delegate_task` Fast Path); route all non-trivial execution, review, investigation, build, and test work through the existing Orchestrator.

<!-- t3-orchestration-default: end -->
