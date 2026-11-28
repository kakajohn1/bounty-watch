"""Clip-brief renderer for the Clipper adapter (#2 Open Track).

Renders a human-readable markdown clip brief from an ``Item`` and its
``TriageResult``: title, timestamps, hook, hashtags and the vertical
format from the proven clip recipe (39 s vertical, logo on screen the
whole clip). The brief is a DRAFT ONLY — a human editor cuts the clip
and posts it; the agent never edits video and never posts anything.

Reuse, not duplication: text from the watched source is untrusted, so
title / hook / hashtags / summary all go through the core
``sanitize_text`` (secret-like tokens become ``[REDACTED]``), and the
file is written with the core ``save_draft``. Only the layout of the
brief itself is clip-specific.

Timestamps live in ``Item.raw`` (``start_s`` / ``end_s`` in seconds).
Live-search items have none — the brief says so plainly instead of
inventing a timestamp.
"""
from __future__ import annotations

from bounty_watch.draft import save_draft
from bounty_watch.items import Item, TriageResult
from bounty_watch.sanitize import sanitize_text

FOOTER = (
    "---\n"
    "DRAFT ONLY — human review required before any edit or post. "
    "Clipper never auto-posts."
)

# Proven clip recipe (Content Rewards GTA VI test, Nov 2026):
# 39 s vertical, logo visible the whole clip, hashtags on the post.
FORMAT_LINE = "Vertical 1080x1920, ~39 s, logo on screen the whole clip"


def format_timestamp(total_seconds) -> str:
    """Seconds -> "MM:SS", or "H:MM:SS" for one hour and up.

    Returns "" for missing / non-numeric / negative input — the caller
    renders that as "to be picked by a human editor".
    """
    try:
        total = int(total_seconds)
    except (TypeError, ValueError):
        return ""
    if total < 0:
        return ""
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _clip_window(raw: dict) -> str:
    """Human-readable clip window, or "" when timestamps are missing."""
    start = format_timestamp((raw or {}).get("start_s"))
    end = format_timestamp((raw or {}).get("end_s"))
    if not start or not end:
        return ""
    try:
        duration = int(raw["end_s"]) - int(raw["start_s"])
    except (KeyError, TypeError, ValueError):
        duration = None
    window = f"{start} – {end}"
    if duration is not None and duration > 0:
        window += f" ({duration} s)"
    return window


def render_clip_brief(item: Item, triage: TriageResult) -> str:
    """Render the markdown clip brief for one moment. Never raises on
    empty fields; untrusted text is sanitised before rendering."""
    raw = item.raw if isinstance(item.raw, dict) else {}
    title = sanitize_text((item.title or "").strip()) or "(untitled moment)"
    show = (item.program or "").strip() or "unknown show"
    source_url = sanitize_text(str(raw.get("source_url") or "").strip())
    moment_url = (item.url or "").strip() or "none"
    hook = sanitize_text(str(raw.get("hook") or "").strip())
    hashtags = raw.get("hashtags") or []
    if isinstance(hashtags, str):
        hashtags = [hashtags]
    tags = " ".join(
        sanitize_text(str(tag).strip())
        for tag in hashtags
        if str(tag).strip()
    )
    window = _clip_window(raw)
    engagement = (item.reward or "").strip() or "no engagement signal"
    summary = sanitize_text((item.summary or "").strip()) or "No summary provided."
    reasons = "; ".join(triage.reasons) if triage.reasons else "no reasons recorded"

    lines = [
        f"# {title}",
        "",
        f"Show: {show}",
        f"Source video: {source_url or 'not stated'}",
        f"Moment link: {moment_url}",
        f"Clip: {window or 'timestamps to be picked by a human editor'}",
        f"Format: {FORMAT_LINE}",
        f"Engagement: {engagement}",
        f"Triage: {triage.score}/100 — {triage.verdict} ({reasons})",
        "",
        "## Hook",
        "",
        hook or "No hook written — pick one before editing.",
        "",
        "## Suggested hashtags",
        "",
        tags or "none suggested",
        "",
        "## Summary",
        "",
        summary,
        "",
        "## Edit notes",
        "",
        "- Cut the window above; keep the clip around 39 seconds.",
        "- Keep the logo visible the whole clip; do not cover it with "
        "captions or the HUD.",
        "- Post with the hashtags above; keep the post up at least 60 days.",
        "- A human editor reviews this brief, cuts the clip and posts it — "
        "the agent never edits video or posts anything.",
        "",
        FOOTER,
        "",
    ]
    return "\n".join(lines)


__all__ = ["format_timestamp", "render_clip_brief", "save_draft"]
