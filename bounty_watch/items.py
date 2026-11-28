"""Shared data shapes for Bounty Watch.

Every watcher returns ``Item`` objects; triage consumes them and returns
``TriageResult``; the draft generator consumes both. Keep these shapes
stable — the dashboard, the registry and the trace log all read them.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Item:
    """One candidate opportunity found by a watcher.

    ``source`` is one of: ``xe`` | ``makefun`` | ``freemint``.
    ``severity`` is a bounty severity (Critical/High/Medium/Low) or None
    when the source does not carry one.
    ``raw`` keeps the untouched source payload for the audit trail.
    """

    id: str
    source: str
    program: str
    title: str
    url: str = ""
    status: str = ""
    severity: str | None = None
    reward: str | None = None
    deadline: str | None = None
    summary: str = ""
    found_at: str = field(default_factory=_utcnow)
    raw: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Item":
        known = {f for f in cls.__dataclass_fields__}
        data = {k: v for k, v in d.items() if k in known}
        data.setdefault("raw", {})
        return cls(**data)


@dataclass
class TriageResult:
    """The outcome of scoring one item.

    ``verdict`` is one of: ``pursue`` (score >= 60), ``watch`` (30-59),
    ``skip`` (< 30, or a duplicate / burned class).
    ``reasons`` must explain the score in plain language — the judge
    reads these, so no bare numbers without a reason.
    """

    item_id: str
    score: int
    verdict: str
    reasons: list = field(default_factory=list)
    reward_likelihood: str = "unknown"  # high | medium | low | unknown

    def to_dict(self) -> dict:
        return asdict(self)
