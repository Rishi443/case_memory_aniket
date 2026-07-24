#!/usr/bin/env python3
"""CI grep-guard: facts table writes only allowed under fact_engine/."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERN = re.compile(r"INSERT\s+INTO\s+facts|UPDATE\s+facts", re.IGNORECASE)
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "egg-info", "dist", "build"}
ALLOWED_PREFIX = ROOT / "fact_engine"


def main() -> int:
    violations: list[str] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in path.parts):
            continue
        # Code only — docs (AGENTS.md / spec) mention the forbidden patterns by name.
        if path.suffix not in {".py", ".sql"}:
            continue
        if path.resolve() == Path(__file__).resolve():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if ALLOWED_PREFIX in path.parents or path.parent == ALLOWED_PREFIX:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if PATTERN.search(line):
                violations.append(f"{path.relative_to(ROOT)}:{i}:{line.strip()}")
    if violations:
        print("grep-guard FAIL: facts writes must go through fact_engine.commit_fact()", file=sys.stderr)
        for v in violations:
            print(v, file=sys.stderr)
        return 1
    print("grep-guard OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
