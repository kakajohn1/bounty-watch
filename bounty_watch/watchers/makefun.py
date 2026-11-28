"""make.fun competition watcher.

Mock mode: reads ``fixtures/mock_makefun.json``.
Live mode: Keenable search for "make.fun competitions", then fetches
the best allowed result page(s) and extracts competition entries
best-effort. Any failure traces an error and returns [].
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..config import Config
from ..items import Item
from ..keenable import KeenableClient, KeenableError
from ..trace import Trace
from .base import Watcher

_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "mock_makefun.json"
_SEARCH_QUERY = "make.fun competitions"
_COMP_RE = re.compile(r"[A-Za-z0-9][\w\- ]{2,60}?(?:competition|challenge|bounty|radar|chess)", re.IGNORECASE)


def _items_from_rows(rows: list) -> list[Item]:
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        out.append(
            Item(
                id=str(row.get("id") or ""),
                source="makefun",
                program=str(row.get("program") or "make.fun"),
                title=str(row.get("title") or ""),
                url=str(row.get("url") or "https://make.fun"),
                status=str(row.get("status") or ""),
                severity=row.get("severity"),
                reward=row.get("reward"),
                deadline=row.get("deadline"),
                summary=str(row.get("summary") or ""),
                raw=dict(row.get("raw") or row),
            )
        )
    return [i for i in out if i.id and i.title]


class MakefunWatcher(Watcher):
    name = "makefun"

    def _fetch_impl(self, config: Config, trace: Trace) -> list[Item]:
        if config.mode == "mock":
            rows = json.loads(_FIXTURE.read_text(encoding="utf-8"))
            items = _items_from_rows(rows)
            return items
        return self._fetch_live(config, trace)

    def _fetch_live(self, config: Config, trace: Trace) -> list[Item]:
        client = KeenableClient(config.keenable_api_key)
        results = client.search(_SEARCH_QUERY, max_results=5)
        if not results:
            trace.event("error", {"where": self.name, "message": "no make.fun search results"})
            return []
        items: list[Item] = []
        for r in results:
            url = r.get("url") or ""
            title = (r.get("title") or "").strip()
            if not url or not title:
                continue
            try:
                page = client.fetch(url)
            except KeenableError as e:
                trace.event("error", {"where": self.name, "message": f"fetch skipped {url}: {e}"})
                continue
            content = page.get("content") or ""
            summary = (r.get("snippet") or r.get("description") or "")[:300]
            if content:
                m = _COMP_RE.search(content)
                if m:
                    title = " ".join(m.group(0).split())[:200]
            items.append(
                Item(
                    id=f"makefun-{len(items) + 1}",
                    source="makefun",
                    program="make.fun",
                    title=title,
                    url=url,
                    status="LISTED",
                    summary=summary,
                    raw={"search_result": r, "page_title": page.get("title") or ""},
                )
            )
            if len(items) >= 3:
                break
        if not items:
            trace.event("error", {"where": self.name, "message": "no make.fun entries parsed"})
            return []
        return items
