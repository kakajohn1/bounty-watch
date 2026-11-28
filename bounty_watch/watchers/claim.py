"""Claim checker watcher — #3 Browser Agent adapter.

Watches claim targets (a contract + a claim page + a wallet) and turns
each one into an ``Item`` that flows through the SAME core as Bounty
Watch: the SQLite dedup registry, the rule-based triage, the draft
step (here a claim report, not a bounty report), the trace log and the
kill switch. This module adds no new pipeline — it is only a source
adapter plus a field mapping:

    claim open + claimable > 0  -> severity High, reward = claimable
    claim open + claimable == 0 -> severity Medium, no reward
    claim closed                -> severity Low, no reward

So the shared triage scores a claim exactly like it scores a bounty
item: open + claimable + fresh + open = pursue (65).

Live mode checks each target two independent, read-only ways:
    1. on-chain (BSC public RPC, ``eth_call`` only): presale
       ``isOpen()``, ``claimable(wallet)``, ``balanceOf(wallet)`` —
       see ``bounty_watch/rpc.py``. This is authoritative for the
       numbers; it needs no browser and no wallet connection.
    2. in-browser (local headless Chromium via CDP, ``--dump-dom``
       fallback): open the claim page and read what it says
       ("Not open yet" vs an open window) — see
       ``bounty_watch/browser.py``. The browser only navigates and
       reads; it never logs in, never connects a wallet, never clicks.

A target with no usable signal in live mode is skipped (traced as an
error), never invented. A state change (closed -> open) is a NEW item:
the Item URL carries a ``#state=<state>`` fragment — the same trick
the clipper uses with ``?t=<start>s`` — so the registry's same-URL
rule does not swallow a genuine state change, while a re-check of the
same state dedups on the exact id.

Mock mode: reads ``fixtures/mock_claims.json`` — canned claim states
(open/closed, claimable amounts), no network, no browser, no RPC.

The checker NEVER claims, NEVER signs, NEVER spends. The draft it
writes says what a human must confirm and then claim themselves on
the claim page.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..browser import read_page
from ..config import Config, is_allowed_url
from ..items import Item
from ..rpc import DEFAULT_RPC_URL, check_target_rpc, format_units
from ..trace import Trace
from .base import Watcher

_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "mock_claims.json"

# Public agent wallet (the same address the project already uses for
# its free-mint work). Override with BOUNTY_WATCH_CLAIM_WALLET; it is
# only ever read (balanceOf / claimable), never signed from.
DEFAULT_WALLET = "0xB6B0524d2a6E2D8643F98e7Afc3E7F20240CcD77"


def _wallet() -> str:
    return (os.environ.get("BOUNTY_WATCH_CLAIM_WALLET") or DEFAULT_WALLET).strip()


TARGETS = [
    {
        "id": "claf",
        "program": "CLAF",
        "name": "Claf Eye $CLAF claim",
        "claim_page": "https://claim.claf.markets",
        "presale": "0x45cd8E05FE67cFf0f961950317b68190Ea4360b0",
        "nft": "0x1c759C4e075103b5B250DB5114B832b17B99C456",
        "token": "0x4eCC958B35d0A51A48f19bC2b2245E4758690fE7",
        "token_symbol": "$CLAF",
        "per_unit": "8,333.3 $CLAF per Eye",
        "nft_unit": "Eyes",
    },
    {
        "id": "ptah-iao",
        "program": "Ptah IAO",
        "name": "Ptah IAO distribution",
        "claim_page": None,  # no claim page: registration only, no window
        "presale": None,
        "nft": None,
        "token": "0x0810c5eb5d86d1b8d408f75bd1f5abefb6d79999",
        "token_symbol": "IAO",
        "per_unit": None,
        "nft_unit": None,
    },
    {
        # Generic target: no contracts, page only. In live mode it is
        # skipped when the page gives no usable signal; it exists so a
        # new target can be added by editing this list, not the code.
        "id": "example",
        "program": "ExampleClaim",
        "name": "Example token claim",
        "claim_page": "https://example.com/claim",
        "presale": None,
        "nft": None,
        "token": None,
        "token_symbol": "",
        "per_unit": None,
        "nft_unit": None,
    },
]

_TARGETS_BY_ID = {t["id"]: t for t in TARGETS}


def _state_url(claim_page: str | None, state: str) -> str:
    """Claim page + state fragment, so a state change is a new URL
    for the registry (same trick as the clipper's ``?t=<start>s``)."""
    base = (claim_page or "").strip()
    if not base:
        return ""
    return f"{base}#state={state}"


def _item_from_check(check: dict) -> Item | None:
    """One normalized check dict -> one Item. Never raises on missing
    fields; returns None when the target id is unknown."""
    target = _TARGETS_BY_ID.get(check.get("target") or "")
    if target is None:
        return None
    state = (check.get("state") or "closed").strip().lower()
    if state not in ("open", "closed"):
        state = "closed"
    claimable = (check.get("claimable") or "").strip()
    claimable_gt_zero = bool(check.get("claimable_gt_zero"))
    program = target["program"]
    wallet = check.get("wallet") or _wallet()

    if state == "open" and claimable_gt_zero:
        severity = "High"
        reward = claimable or None
        title = f"{program} claim is open — {claimable} claimable" if claimable else f"{program} claim is open"
    elif state == "open":
        severity = "Medium"
        reward = None
        title = f"{program} claim is open — nothing claimable for this wallet"
    else:
        severity = "Low"
        reward = None
        title = f"{program} claim is closed — nothing claimable yet"

    summary = _summary_for(check, target, state, claimable_gt_zero)
    return Item(
        id=f"claim-{target['id']}-{state}",
        source="claim",
        program=program,
        title=title,
        url=_state_url(target.get("claim_page"), state),
        status=state,
        severity=severity,
        reward=reward,
        summary=summary,
        raw={
            "target": target["id"],
            "name": target["name"],
            "claim_page": target.get("claim_page"),
            "wallet": wallet,
            "claim_state": state,
            "claimable": claimable,
            "claimable_raw": check.get("claimable_raw"),
            "claimable_gt_zero": claimable_gt_zero,
            "held": check.get("held"),
            "per_unit": target.get("per_unit"),
            "page_says_not_open": check.get("page_says_not_open"),
            "rpc_checked": check.get("rpc_checked"),
            "note": (check.get("note") or "").strip(),
        },
    )


def _summary_for(check: dict, target: dict, state: str, claimable_gt_zero: bool) -> str:
    """Human sentence for the draft. Deliberately avoids reward words
    ("prize", "reward", "bounty", "$") when nothing is claimable, so
    the shared triage does not credit a reward that is not there."""
    parts: list[str] = []
    page_says_closed = check.get("page_says_not_open")
    if state == "open" and claimable_gt_zero:
        held = (check.get("held") or "").strip()
        per_unit = (target.get("per_unit") or "").strip()
        claimable = (check.get("claimable") or "").strip()
        if held and per_unit and claimable:
            parts.append(f"{held} × {per_unit} = {claimable} claimable.")
        elif claimable:
            parts.append(f"{claimable} claimable.")
        parts.append("Page and chain agree the window is open.")
    elif state == "open":
        parts.append(
            "The claim page loads and the window is open, but the "
            "on-chain claimable amount for this wallet is 0."
        )
    elif target.get("claim_page"):
        parts.append(
            "The claim page says not open yet and the on-chain "
            "claimable amount is 0."
        )
    else:
        parts.append(
            "No distribution yet; the on-chain balance is 0 at last check."
        )
    if page_says_closed is True and state == "open":
        parts.append("Note: the page still shows a closed message — chain state wins.")
    note = (check.get("note") or "").strip()
    if note:
        parts.append(note)
    return " ".join(parts)


def _check_target_live(target: dict, rpc_url: str, trace: Trace) -> dict | None:
    """Live check of one target: RPC first, browser second.

    Returns a normalized check dict, or None when no usable signal
    exists (traced as an error by the caller)."""
    wallet = _wallet()
    rpc = check_target_rpc(rpc_url, {**target, "wallet": wallet})
    page_says_not_open = None
    if target.get("claim_page"):
        if not is_allowed_url(target["claim_page"]):
            trace.event(
                "error",
                {"where": "claim-browser",
                 "message": f"claim page off the allow-list, browser check skipped for {target['id']}"},
            )
        else:
            page = read_page(target["claim_page"])
            if page is not None:
                page_says_not_open = "not open yet" in page.get("text", "").lower()
            else:
                trace.event(
                    "error",
                    {"where": "claim-browser",
                     "message": f"browser unavailable for {target['id']}"},
                )

    # State: the chain is authoritative when it answers.
    if target.get("presale"):
        if rpc["is_open"] is not None:
            state = "open" if rpc["is_open"] else "closed"
        elif (rpc["claimable"] or 0) > 0:
            state = "open"
        else:
            return None
    else:
        balance = rpc["token_balance"]
        if balance is None and rpc["nft_balance"] is None:
            return None
        state = "open" if (balance or 0) > 0 else "closed"

    claimable_raw = rpc["claimable"]
    if claimable_raw is not None and target.get("token_symbol"):
        claimable = (
            f"{format_units(claimable_raw, rpc['decimals'])} {target['token_symbol']}"
        )
    elif claimable_raw is not None:
        claimable = format_units(claimable_raw, rpc["decimals"])
    elif state == "closed":
        claimable = f"0 {target['token_symbol']}".strip()
    else:
        claimable = "unknown"
    held = None
    if rpc["nft_balance"] is not None and target.get("nft_unit"):
        held = f"{rpc['nft_balance']} {target['nft_unit']}"
    return {
        "target": target["id"],
        "state": state,
        "claimable": claimable,
        "claimable_raw": claimable_raw,
        "claimable_gt_zero": bool(claimable_raw and claimable_raw > 0),
        "held": held,
        "page_says_not_open": page_says_not_open,
        "rpc_checked": rpc["checked"],
        "wallet": wallet,
        "note": "",
    }


class ClaimWatcher(Watcher):
    name = "claim"

    def _fetch_impl(self, config: Config, trace: Trace) -> list[Item]:
        if config.mode == "mock":
            rows = json.loads(_FIXTURE.read_text(encoding="utf-8"))
            items = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                item = _item_from_check({**row, "wallet": _wallet()})
                if item is not None:
                    items.append(item)
            return items
        return self._fetch_live(config, trace)

    def _fetch_live(self, config: Config, trace: Trace) -> list[Item]:
        rpc_url = os.environ.get("BOUNTY_WATCH_BSC_RPC") or DEFAULT_RPC_URL
        items: list[Item] = []
        for target in TARGETS:
            try:
                check = _check_target_live(target, rpc_url, trace)
            except Exception as e:  # one target must never kill the run
                trace.event("error", {"where": self.name, "message": f"{target['id']}: {e}"})
                continue
            if check is None:
                trace.event(
                    "error",
                    {"where": self.name, "message": f"{target['id']}: no usable on-chain signal"},
                )
                continue
            item = _item_from_check(check)
            if item is not None:
                items.append(item)
        return items


__all__ = ["ClaimWatcher", "TARGETS", "DEFAULT_WALLET"]
