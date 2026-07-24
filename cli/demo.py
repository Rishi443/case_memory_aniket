"""M-0 stub: fixture presence check. Full recall demo lands in M-1."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"


def main() -> None:
    snapshot = json.loads((FIXTURES / "case_snapshot.json").read_text())
    stream = json.loads((FIXTURES / "event_stream.json").read_text())
    print(f"case_id={snapshot['case_id']} events={len(stream['events'])}")
    print("(M-0 scaffold — run after M-1 for commit_fact + recall demo)")


if __name__ == "__main__":
    main()
