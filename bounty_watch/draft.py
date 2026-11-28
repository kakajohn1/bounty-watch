"""Draft report generator for Bounty Watch.

Renders a human-readable markdown draft from an ``Item`` and its
``TriageResult`` and saves it to a local file. This module only writes
files — it never sends or submits anything anywhere.
"""
from __future__ import annotations

import re
from pathlib import Path

from bounty_watch.items import Item, TriageResult
from bounty_watch.sanitize import sanitize_text

FOOTER = (
    "---\n"
    "DRAFT ONLY — human review required before any submission. "
    "Bounty Watch never auto-submits."
)

_MAX_SAFE_ID_LEN = 64


def _safe_id(item_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", item_id or "")
    safe = safe[:_MAX_SAFE_ID_LEN].strip("._") or "item"
    return safe


def render_draft(item: Item, triage: TriageResult) -> str:
    """Render the markdown draft for one item. Never raises on empty fields."""
    # Title and summary come from untrusted input. Scrub secret-like
    # tokens before they can be copied verbatim into the deliverable.
    title = sanitize_text((item.title or "").strip()) or "(untitled)"
    severity = (item.severity or "").strip() or "unknown"
    status = (item.status or "").strip() or "unknown"
    reward = (item.reward or "").strip() or "none stated"
    deadline = (item.deadline or "").strip() or "none stated"
    summary = sanitize_text((item.summary or "").strip()) or "No summary provided."
    url = (item.url or "").strip() or "none"
    found_at = (item.found_at or "").strip() or "unknown"
    reasons = "; ".join(triage.reasons) if triage.reasons else "no reasons recorded"

    lines = [
        f"# {title}",
        "",
        f"Program: {item.program or 'unknown'}",
        f"Source: {item.source or 'unknown'}",
        f"Severity: {severity}",
        f"Status: {status}",
        f"Reward: {reward}",
        f"Deadline: {deadline}",
        f"Triage: {triage.score}/100 — {triage.verdict} ({reasons})",
        "",
        "## Summary",
        "",
        summary,
        "",
        "## Evidence",
        "",
        f"- URL: {url}",
        f"- Found: {found_at}",
        f"- Source ref: {item.source or 'unknown'}/{item.id or 'unknown'}",
        "",
        "## Suggested next steps",
        "",
        "- Verify the claim against the program's official rules and scope "
        "before spending more time on it.",
        "- Reproduce the finding with a minimal, documented test case and "
        "keep the evidence (logs, screenshots, transaction hashes).",
        "- File the report through the program's official channel only after "
        "a human has reviewed this draft and confirmed it is accurate.",
        "",
        FOOTER,
        "",
    ]
    return "\n".join(lines)


def save_draft(run_dir, item: Item, body: str) -> Path:
    """Write ``body`` to ``<run_dir>/drafts/<safe_id>.md`` and return the path."""
    drafts_dir = Path(run_dir) / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    path = drafts_dir / f"{_safe_id(item.id)}.md"
    path.write_text(body, encoding="utf-8")
    return path
