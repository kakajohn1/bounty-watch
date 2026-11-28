"""XE Network bounty-board watcher.

Mock mode: reads ``fixtures/mock_xe_board.json``.
Live mode: fetches the XE board page through Keenable and extracts
ticket entries best-effort.

Known fact: the board's JSON route 404s for every ticket, so live mode
never relies on JSON — it fetches the rendered page and regex-scans it
for ``XE-<number>`` entries. If the fetch fails or no ticket is found,
it traces an error and returns [] (never crashes).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..config import Config
from ..items import Item
from ..keenable import KeenableClient
from ..trace import Trace
from .base import Watcher

_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "mock_xe_board.json"
# The real board lives at bounty.xe.network (the JSON route 404s, so the
# live watcher reads this rendered page instead).
_BOARD_URL = "https://bounty.xe.network/?status=open"
_TICKET_RE = re.compile(r"\b(XE-\d{4,})\b")
_STATUS_RE = re.compile(r"^(Accepted|Triaging|Fixing|New|Closed|Duplicate)\s*$", re.MULTILINE)
_CLAIMED_RE = re.compile(r"claimed\s+(Critical|Severe|High|Medium|Low)", re.IGNORECASE)

# XE calls one tier "Severe"; triage only knows Critical/High/Medium/Low.
_SEVERITY_MAP = {"severe": "High"}


def _items_from_rows(rows: list) -> list[Item]:
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        out.append(
            Item(
                id=str(row.get("id") or ""),
                source="xe",
                program=str(row.get("program") or "XE Network testnet bounty"),
                title=str(row.get("title") or ""),
                url=str(row.get("url") or _BOARD_URL),
                status=str(row.get("status") or ""),
                severity=row.get("severity"),
                reward=row.get("reward"),
                deadline=row.get("deadline"),
                summary=str(row.get("summary") or ""),
                raw=dict(row.get("raw") or row),
            )
        )
    return [i for i in out if i.id and i.title]


class XEWatcher(Watcher):
    name = "xe"

    def _fetch_impl(self, config: Config, trace: Trace) -> list[Item]:
        if config.mode == "mock":
            rows = json.loads(_FIXTURE.read_text(encoding="utf-8"))
            items = _items_from_rows(rows)
            return items
        return self._fetch_live(config, trace)

    def _fetch_live(self, config: Config, trace: Trace) -> list[Item]:
        client = KeenableClient(config.keenable_api_key)
        page = client.fetch(_BOARD_URL)
        content = page.get("content") or ""
        if not content:
            trace.event("error", {"where": self.name, "message": "empty XE board page"})
            return []
        items: list[Item] = []
        seen: set[str] = set()
        for m in _TICKET_RE.finditer(content):
            ticket = m.group(1)
            if ticket in seen:
                continue
            seen.add(ticket)
            # The board renders each ticket as: ticket link line, then a
            # title link line, then a status line, then "claimed <severity>".
            # The title link points at /bounty/<ticket>; its text is the
            # title. It may itself start with "[Low]" etc., so find the
            # link by its URL marker and read back to the opening "[".
            title = ticket
            status = "UNKNOWN"
            marker = f"](https://bounty.xe.network/bounty/{ticket})"
            idx = content.find(marker, m.start(), m.start() + 1200)
            if idx != -1:
                line_start = content.rfind("\n", 0, idx) + 1
                if content[line_start] == "[":
                    title = " ".join(content[line_start + 1: idx].split())[:200]
                # Status: first recognised status word after the title link.
                rest = content[idx + len(marker): idx + len(marker) + 200]
                st = _STATUS_RE.search(rest)
                if st:
                    status = st.group(1)
            # Severity: "claimed <tier>" near the ticket.
            sev = None
            cl = _CLAIMED_RE.search(content[m.start(): m.start() + 1200])
            if cl:
                sev = _SEVERITY_MAP.get(cl.group(1).lower(), cl.group(1))
            items.append(
                Item(
                    id=ticket,
                    source="xe",
                    program="XE Network",
                    title=title,
                    url=f"https://bounty.xe.network/bounty/{ticket}",
                    status=status,
                    severity=sev,
                    summary="Ticket found on the XE bounty board (best-effort parse; board JSON route 404s).",
                    raw={"ticket": ticket, "board_url": _BOARD_URL},
                )
            )
        if not items:
            trace.event("error", {"where": self.name, "message": "no XE tickets parsed from board page"})
            return []
        return items
