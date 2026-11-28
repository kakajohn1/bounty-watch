"""Audit trail: every run leaves a JSONL trace.

One line per event: ``{"ts", "kind", "data"}``. The dashboard reads this
file, and the judges can read it too — it is the proof of what the agent
saw, decided, called and got back.

Event kinds (keep these exact strings):
    run_start, run_end, watcher_start, watcher_result, dedup_decision,
    triage_result, draft_created, kill_switch, error
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Trace:
    """Append-only JSONL trace for one run."""

    def __init__(self, run_dir: Path):
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.run_dir / "trace.jsonl"
        self._fh = open(self.path, "a", encoding="utf-8")

    def event(self, kind: str, data: dict | None = None) -> None:
        rec = {"ts": _utcnow(), "kind": kind, "data": data or {}}
        self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self._fh.flush()

    def run_start(self, mode: str, sources: list) -> None:
        self.event("run_start", {"mode": mode, "sources": sources})

    def run_end(self, summary: dict) -> None:
        self.event("run_end", summary)

    def error(self, where: str, message: str) -> None:
        self.event("error", {"where": where, "message": message})

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass

    def __enter__(self) -> "Trace":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def read_trace(path: Path, limit: int = 200) -> list:
    """Read the last ``limit`` events from a trace file (dashboard use)."""
    path = Path(path)
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
