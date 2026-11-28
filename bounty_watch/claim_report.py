"""Claim-report renderer for the Claim checker adapter (#3 Browser Agent).

Renders a human-readable markdown claim report from an ``Item`` and
its ``TriageResult``: target, claim window status, claimable amount,
what the page said, what the chain said, and the one action a human
must take. The report is a DRAFT ONLY — a human confirms it and then
claims on the claim page themselves. The checker never claims, never
signs, never spends.

Reuse, not duplication: text from the claim page and the chain is
untrusted, so title / summary / wallet / page signals all go through
the core ``sanitize_text`` (secret-like tokens become ``[REDACTED]``),
and the file is written with the core ``save_draft``. Only the layout
of the report itself is claim-specific.

Claim state lives in ``Item.raw`` (``claim_state``, ``claimable``,
``held``, ``page_says_not_open``, ``rpc_checked``). Live items carry
the RPC numbers; mock items carry the canned fixture values — the
renderer reads the same keys either way.
"""
from __future__ import annotations

from bounty_watch.draft import save_draft
from bounty_watch.items import Item, TriageResult
from bounty_watch.sanitize import sanitize_text

FOOTER = (
    "---\n"
    "DRAFT ONLY — human review required before any claim. "
    "Claim checker never claims, signs, or spends."
)


def short_wallet(address: str) -> str:
    """EVM address -> "0xB6B0…CcD77" (first 6 + last 4 chars).

    The full address is a 40-hex string, which the core sanitizer
    rightly redacts as secret-shaped — so the draft shows the
    truncated form (enough for a human to tell wallets apart) while
    the full address stays in the trace's raw payload for forensics.
    Non-address input is returned unchanged.
    """
    addr = (address or "").strip()
    if len(addr) == 42 and addr.startswith("0x"):
        return f"{addr[:6]}…{addr[-4:]}"
    return addr


def render_claim_report(item: Item, triage: TriageResult) -> str:
    """Render the markdown claim report for one target. Never raises
    on empty fields; untrusted text is sanitised before rendering."""
    raw = item.raw if isinstance(item.raw, dict) else {}
    title = sanitize_text((item.title or "").strip()) or "(untitled claim)"
    name = sanitize_text(str(raw.get("name") or "").strip()) or (item.program or "unknown")
    page = sanitize_text(str(raw.get("claim_page") or "").strip())
    wallet = sanitize_text(short_wallet(str(raw.get("wallet") or "").strip()))
    state = str(raw.get("claim_state") or (item.status or "")).strip().lower() or "unknown"
    claimable = sanitize_text(str(raw.get("claimable") or "").strip()) or "unknown"
    held = sanitize_text(str(raw.get("held") or "").strip())
    per_unit = sanitize_text(str(raw.get("per_unit") or "").strip())
    page_signal = raw.get("page_says_not_open")
    if page_signal is True:
        page_says = "page says not open yet"
    elif page_signal is False:
        page_says = "page shows the window open"
    else:
        page_says = "page not checked (no claim page, or browser unavailable)"
    chain_says = "chain checked" if raw.get("rpc_checked") else "chain not checked (mock data)"
    summary = sanitize_text((item.summary or "").strip()) or "No summary provided."
    reasons = "; ".join(triage.reasons) if triage.reasons else "no reasons recorded"

    if state == "open" and (item.reward or "").strip():
        action = (
            "A claim is open and something is claimable. A human confirms "
            "the amount on the claim page, then claims there — the agent "
            "never claims on anyone's behalf."
        )
    elif state == "open":
        action = (
            "The window is open but nothing is claimable for this wallet. "
            "No action needed — re-check on the next run."
        )
    else:
        action = (
            "The claim is not open. No action needed — re-check on the "
            "next run; claim only after a human confirms the window opened."
        )

    lines = [
        f"# {title}",
        "",
        f"Target: {name}",
        f"Claim page: {page or 'none (no claim page for this target)'}",
        f"Wallet: {wallet or 'unknown'}",
        f"Status: {state}",
        f"Claimable: {claimable}",
        f"Held: {held or 'not stated'}",
        f"Rate: {per_unit or 'not stated'}",
        f"Signals: {page_says}; {chain_says}",
        f"Triage: {triage.score}/100 — {triage.verdict} ({reasons})",
        "",
        "## Summary",
        "",
        summary,
        "",
        "## What to do next",
        "",
        f"- {action}",
        "- Do not paste a seed phrase or private key anywhere to claim — "
        "a real claim page never asks for one.",
        "",
        FOOTER,
        "",
    ]
    return "\n".join(lines)


__all__ = ["render_claim_report", "short_wallet", "save_draft"]
