"""Free-mint / airdrop pages watcher.

Mock mode: reads ``fixtures/mock_freemint.json``.
Live mode: Keenable searches for "free mint BSC" and "airdrop testnet"
(plus a site-scoped search on zns.bio), then turns the best search
results into Items best-effort. Any failure traces an error and
returns [].
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import Config
from ..items import Item
from ..keenable import KeenableClient
from ..trace import Trace
from .base import Watcher

_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "mock_freemint.json"
_QUERIES = [
    ("free mint BSC", None),
    ("airdrop testnet", None),
    ("airdrops", "zns.bio"),
]


def _items_from_rows(rows: list) -> list[Item]:
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        out.append(
            Item(
                id=str(row.get("id") or ""),
                source="freemint",
                program=str(row.get("program") or "free mint / airdrop"),
                title=str(row.get("title") or ""),
                url=str(row.get("url") or "https://zns.bio/airdrops"),
                status=str(row.get("status") or ""),
                severity=row.get("severity"),
                reward=row.get("reward"),
                deadline=row.get("deadline"),
                summary=str(row.get("summary") or ""),
                raw=dict(row.get("raw") or row),
            )
        )
    return [i for i in out if i.id and i.title]


class FreemintWatcher(Watcher):
    name = "freemint"

    def _fetch_impl(self, config: Config, trace: Trace) -> list[Item]:
        if config.mode == "mock":
            rows = json.loads(_FIXTURE.read_text(encoding="utf-8"))
            items = _items_from_rows(rows)
            return items
        return self._fetch_live(config, trace)

    def _fetch_live(self, config: Config, trace: Trace) -> list[Item]:
        client = KeenableClient(config.keenable_api_key)
        items: list[Item] = []
        seen_urls: set[str] = set()
        for query, site in _QUERIES:
            try:
                results = client.search(query, max_results=5, site=site)
            except Exception as e:
                trace.event("error", {"where": self.name, "message": f"search failed ({query}): {e}"})
                continue
            for r in results:
                url = (r.get("url") or "").strip()
                title = (r.get("title") or "").strip()
                if not url or not title or url in seen_urls:
                    continue
                seen_urls.add(url)
                items.append(
                    Item(
                        id=f"freemint-{len(items) + 1}",
                        source="freemint",
                        program="free mint / airdrop",
                        title=title[:200],
                        url=url,
                        status="LISTED",
                        summary=(r.get("snippet") or r.get("description") or "")[:300],
                        raw={"search_result": r, "query": query},
                    )
                )
            if len(items) >= 5:
                break
        if not items:
            trace.event("error", {"where": self.name, "message": "no free-mint/airdrop results"})
            return []
        return items
