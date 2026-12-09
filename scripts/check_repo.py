#!/usr/bin/env python3
"""Verify repository integrity: valid JSON config, resolved relative links, and no host paths/secrets."""

import json
import pathlib
import re
import sys
from typing import List

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SKILLS_DIR = REPO_ROOT / "skills"

EXPECTED_SKILLS = [
    "t3-orchestrator",
    "t3-memory",
    "artifact",
    "settle",
    "arena",
    "code-review",
    "code-review-adversarial",
    "code-review-breaking-changes",
    "code-review-comments-docs",
    "code-review-concurrency",
    "code-review-context",
    "code-review-correctness",
    "code-review-deep-module",
    "code-review-distributed",
    "code-review-performance",
    "code-review-simplicity",
    "code-review-storage",
    "code-review-testing",
    "doc-review",
    "codebase-design",
]

HOST_OR_SECRET_PATTERNS = [
    ("host_path", re.compile(r"(?:/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|/data/[A-Za-z0-9._-]+)")),
    ("secret_token", re.compile(r"(?:ghp_[A-Za-z0-9]{10,}|gho_[A-Za-z0-9]{10,}|\bsk-[A-Za-z0-9]{16,})")),
]

LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")


def main() -> int:
    errors: List[str] = []

    for skill in EXPECTED_SKILLS:
        if not (SKILLS_DIR / skill / "SKILL.md").is_file():
            errors.append(f"Missing skill: skills/{skill}/SKILL.md")

    orch_json = SKILLS_DIR / "t3-orchestrator" / "orchestration.json"
    try:
        cfg = json.loads(orch_json.read_text(encoding="utf-8"))
        for key in ("orchestrator", "workers"):
            if key not in cfg:
                errors.append(f"orchestration.json missing top-level key: {key}")
    except Exception as exc:
        errors.append(f"Invalid orchestration.json: {exc}")

    scanned = 0
    for fpath in sorted(REPO_ROOT.rglob("*")):
        if not fpath.is_file() or ".git" in fpath.parts or "__pycache__" in fpath.parts:
            continue
        if fpath == pathlib.Path(__file__).resolve():
            continue
        scanned += 1
        rel = fpath.relative_to(REPO_ROOT).as_posix()
        try:
            text = fpath.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for tag, rx in HOST_OR_SECRET_PATTERNS:
                m = rx.search(line)
                if m:
                    errors.append(f"[{tag}] {rel}:{lineno} matched {m.group(0)!r}")

    for md in sorted(REPO_ROOT.rglob("*.md")):
        if ".git" in md.parts:
            continue
        for lineno, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            for target in LINK_RE.findall(line):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                path_part = target.split("#", 1)[0]
                if not path_part:
                    continue
                resolved = (md.parent / path_part).resolve()
                try:
                    resolved.relative_to(REPO_ROOT.resolve())
                except ValueError:
                    errors.append(f"[broken_link] {md.relative_to(REPO_ROOT)}:{lineno} -> {target} escapes repo")
                    continue
                if not resolved.exists():
                    errors.append(f"[broken_link] {md.relative_to(REPO_ROOT)}:{lineno} -> {target} missing")

    if errors:
        print(f"[check] FAILED with {len(errors)} issue(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"[check] PASSED ({len(EXPECTED_SKILLS)} skills, {scanned} files checked, 0 issues)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
