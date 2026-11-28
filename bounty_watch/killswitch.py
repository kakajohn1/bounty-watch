"""Kill switch: one action stops everything, mid-run.

The switch is a plain file (``data/STOP`` by default). Any human — or
the dashboard's STOP button — creates it; the run loop checks it before
every watcher and before every draft, and raises ``KillSwitchEngaged``
the moment it appears. A stopped run exits cleanly, keeps its trace,
and records the stop as a ``kill_switch`` event.

This is enforced in code, not by asking the model to be careful:
``check()`` is called on the hot path of ``__main__.py`` and inside
every watcher's ``fetch()``.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class KillSwitchEngaged(Exception):
    """Raised when the kill switch file exists. Carries the stop reason."""


class KillSwitch:
    def __init__(self, path: Path):
        self.path = Path(path)

    def is_stopped(self) -> bool:
        return self.path.exists()

    def stop(self, reason: str = "manual") -> None:
        """Engage the switch. Idempotent — safe to call twice."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "reason": reason,
        }
        self.path.write_text(json.dumps(payload), encoding="utf-8")

    def clear(self) -> None:
        """Disengage (human only, after reviewing the trace)."""
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def reason(self) -> str:
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get("reason", "")
        except Exception:
            return ""

    def check(self) -> None:
        """Raise if the switch is engaged. Call on the hot path."""
        if self.is_stopped():
            raise KillSwitchEngaged(self.reason() or "STOP file present")
