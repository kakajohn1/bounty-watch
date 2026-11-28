"""Deterministic triage scoring for Bounty Watch.

Pure rules — no LLM, no network, no API calls. Every point of the score
is explained in plain English in ``reasons`` because a judge reads them.

Scoring (0-100, clamped):
  severity   Critical 40 | High 30 | Medium 20 | Low 10 | None/unknown 15
  reward     +20 if a reward is stated or a reward word appears in the
             title/summary; +10 if the program is a known payer
  freshness  +10 if found < 7 days ago; +5 if < 30 days; +0 otherwise
  status     +5 if triaging/new/open/submitted; -20 if closed/duplicate/
             resolved

Verdict: score >= 60 pursue; 30-59 watch; < 30 skip.
Duplicates and burned classes short-circuit to score 0 / skip.
"""
from __future__ import annotations

from datetime import datetime, timezone

from bounty_watch.items import Item, TriageResult

KNOWN_PAYING = {"XE Network", "make.fun", "Lightspark", "Trestle"}

_SEVERITY_POINTS = {
    "critical": 40,
    "high": 30,
    "medium": 20,
    "low": 10,
}

_REWARD_WORDS = ("prize", "reward", "bounty", "$")

_OPEN_STATUSES = {"triaging", "new", "open", "submitted"}
_CLOSED_MARKERS = ("closed", "duplicate", "resolved", "ended", "expired")


def _has_reward_text(item: Item) -> bool:
    """True when a reward is stated or a reward word appears."""
    if (item.reward or "").strip():
        return True
    haystack = f"{item.title or ''} {item.summary or ''}".lower()
    return any(word in haystack for word in _REWARD_WORDS)


def _is_known_paying(program: str | None) -> bool:
    """True when the program names (or contains) a known payer.

    Substring match on purpose: real program labels vary
    ("XE Network testnet bounty", "make.fun tiny-chess-01") while the
    payer is the same. A bare substring is a small false-positive
    risk, accepted — the score is a triage signal, not a payout.
    """
    if not program:
        return False
    wanted = program.strip().lower()
    return any(known.lower() in wanted for known in KNOWN_PAYING)


def _parse_found_at(found_at: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp; None when missing/unparseable."""
    if not found_at or not isinstance(found_at, str):
        return None
    text = found_at.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _reward_likelihood(item: Item, has_reward: bool, known_paying: bool) -> str:
    if not (item.title or "").strip() and not (item.summary or "").strip():
        return "unknown"
    if has_reward and known_paying:
        return "high"
    if has_reward or known_paying:
        return "medium"
    return "low"


def triage(item: Item, registry=None) -> TriageResult:
    """Score one item. Never raises on empty/None fields."""
    # Step 1: duplicate check — short-circuits everything else.
    if registry is not None:
        try:
            is_dup, dup_reason = registry.is_duplicate(item)
        except Exception:
            is_dup, dup_reason = False, ""
        if is_dup:
            return TriageResult(
                item_id=item.id,
                score=0,
                verdict="skip",
                reasons=[f"duplicate: {dup_reason or 'already seen'}"],
                reward_likelihood="unknown",
            )
        # Step 2: burned-class check.
        try:
            is_burned, burn_reason = registry.is_burned(
                item.program, item.title
            )
        except Exception:
            is_burned, burn_reason = False, ""
        if is_burned:
            return TriageResult(
                item_id=item.id,
                score=0,
                verdict="skip",
                reasons=[f"burned class: {burn_reason or 'known dead end'}"],
                reward_likelihood="unknown",
            )

    reasons: list[str] = []
    score = 0

    # Severity.
    sev_key = (item.severity or "").strip().lower()
    sev_points = _SEVERITY_POINTS.get(sev_key, 15)
    sev_label = (item.severity or "").strip() or "unknown"
    if sev_key not in _SEVERITY_POINTS:
        sev_label = "unknown"
    reasons.append(f"severity {sev_label} (+{sev_points})")
    score += sev_points

    # Reward.
    has_reward = _has_reward_text(item)
    if has_reward:
        reasons.append("reward mentioned (+20)")
        score += 20
    else:
        reasons.append("no reward mentioned (+0)")
    known_paying = _is_known_paying(item.program)
    if known_paying:
        reasons.append(f"known paying program {item.program.strip()} (+10)")
        score += 10
    else:
        reasons.append("program not a known payer (+0)")

    # Freshness.
    found = _parse_found_at(item.found_at)
    if found is None:
        reasons.append("found date unknown (+0)")
    else:
        age_days = (datetime.now(timezone.utc) - found).total_seconds() / 86400
        if age_days < 7:
            reasons.append("fresh — found less than 7 days ago (+10)")
            score += 10
        elif age_days < 30:
            reasons.append("recent — found less than 30 days ago (+5)")
            score += 5
        else:
            reasons.append("stale — found 30 or more days ago (+0)")

    # Status.
    status = (item.status or "").strip().lower()
    if any(marker in status for marker in _CLOSED_MARKERS):
        reasons.append(f"status {status or 'closed'} (-20)")
        score -= 20
    elif status in _OPEN_STATUSES:
        reasons.append(f"status {status} (+5)")
        score += 5
    else:
        reasons.append(f"status {status or 'unknown'} (+0)")

    score = max(0, min(100, score))
    if score >= 60:
        verdict = "pursue"
    elif score >= 30:
        verdict = "watch"
    else:
        verdict = "skip"

    return TriageResult(
        item_id=item.id,
        score=score,
        verdict=verdict,
        reasons=reasons,
        reward_likelihood=_reward_likelihood(item, has_reward, known_paying),
    )
