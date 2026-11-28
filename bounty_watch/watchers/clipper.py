"""Clipper watcher — #2 Open Track adapter.

Watches source videos (streams / podcasts) for clip-worthy moments and
turns each moment into an ``Item`` that flows through the SAME core as
Bounty Watch: the SQLite dedup registry, the rule-based triage, the
draft step (here a clip brief, not a bounty report), the trace log and
the kill switch. This module adds no new pipeline — it is only a
source adapter plus a field mapping:

    fixture ``strength`` (high/medium/low) -> ``Item.severity``
    fixture ``engagement`` (e.g. "1.2M views in 24h") -> ``Item.reward``
    fixture ``start_s`` / ``end_s`` -> ``Item.raw`` (the brief renders them)

So the shared triage scores a moment exactly like it scores a bounty
item: strong moment + engagement signal + fresh + open = pursue.

Mock mode: reads ``fixtures/mock_clipper.json``. The fixture uses
``mock://`` source URLs on purpose — they are openly mock data, never
a real video. Each moment's ``Item.url`` is the source URL plus a
``?t=<start>s`` timestamp, so moments from one video get distinct
URLs and only true re-listings dedup against each other.

Live mode: Keenable search for recent clip-worthy stream moments
(read-only, same pattern as the freemint watcher). A live result has
no timestamps yet — the brief says so and a human picks them. Any
failure traces an error and returns [].
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import Config
from ..items import Item
from ..keenable import KeenableClient
from ..trace import Trace
from .base import Watcher

_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "mock_clipper.json"
_QUERIES = [
    "GTA 6 stream funny moment",
    "Kai Cenat GTA 6 clip",
]

_SEVERITY_BY_STRENGTH = {
    "high": "High",
    "medium": "Medium",
    "low": "Low",
}


def _moment_url(source_url: str, start_s) -> str:
    """Moment-specific URL: source video + timestamp, so two moments
    from one video never collide in the registry's same-URL rule."""
    base = (source_url or "").strip()
    if not base:
        return ""
    try:
        start = int(start_s)
    except (TypeError, ValueError):
        return base
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}t={start}s"


def _items_from_rows(rows: list) -> list[Item]:
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        strength = str(row.get("strength") or "").strip().lower()
        out.append(
            Item(
                id=str(row.get("id") or ""),
                source="clipper",
                program=str(row.get("program") or "clip source"),
                title=str(row.get("title") or ""),
                url=_moment_url(
                    str(row.get("source_url") or ""), row.get("start_s")
                ),
                status="open",
                severity=_SEVERITY_BY_STRENGTH.get(strength),
                reward=row.get("engagement"),
                summary=str(row.get("summary") or ""),
                raw=dict(row),
            )
        )
    return [i for i in out if i.id and i.title]


class ClipperWatcher(Watcher):
    name = "clipper"

    def _fetch_impl(self, config: Config, trace: Trace) -> list[Item]:
        if config.mode == "mock":
            rows = json.loads(_FIXTURE.read_text(encoding="utf-8"))
            return _items_from_rows(rows)
        return self._fetch_live(config, trace)

    def _fetch_live(self, config: Config, trace: Trace) -> list[Item]:
        client = KeenableClient(config.keenable_api_key)
        items: list[Item] = []
        seen_urls: set[str] = set()
        for query in _QUERIES:
            try:
                results = client.search(query, max_results=5)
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
                        id=f"clipper-live-{len(items) + 1}",
                        source="clipper",
                        program="live search — clip candidate",
                        title=title[:200],
                        url=url,
                        status="open",
                        severity="Medium",
                        summary=(r.get("snippet") or r.get("description") or "")[:300],
                        raw={
                            "search_result": r,
                            "query": query,
                            "note": "candidate video — timestamps to be picked by a human editor",
                        },
                    )
                )
            if len(items) >= 5:
                break
        if not items:
            trace.event("error", {"where": self.name, "message": "no clip candidates found"})
            return []
        return items
