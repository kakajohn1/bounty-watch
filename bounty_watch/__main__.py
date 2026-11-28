"""Bounty Watch — run one monitoring pass.

Flow: load config -> open trace -> check kill switch -> seed registry ->
run watchers (XE, make.fun, free-mint) -> dedup -> triage -> draft ->
write report -> close trace. Read-only throughout: the agent never
submits, signs, or spends anything.

Usage:
    python3 -m bounty_watch --mock            # no network, no key (judge path)
    python3 -m bounty_watch --live            # Keenable live sources
    python3 -m bounty_watch --mock --dashboard  # run, then serve the monitor
    python3 -m bounty_watch --mock --no-seed  # skip seeding the registry
    python3 -m bounty_watch --mock --clipper  # #2 Clipper adapter (Open Track)
    python3 -m bounty_watch --mock --claim    # #3 Claim checker (Browser Agent)
    python3 -m bounty_watch --live --claim    # live claim check (public RPC
                                               # + local browser, no key needed)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from bounty_watch.claim_report import render_claim_report
from bounty_watch.clip_brief import render_clip_brief
from bounty_watch.config import load_config
from bounty_watch.items import Item
from bounty_watch.killswitch import KillSwitch, KillSwitchEngaged
from bounty_watch.registry import Registry
from bounty_watch.trace import Trace
from bounty_watch.triage import triage
from bounty_watch.draft import render_draft, save_draft
from bounty_watch.watchers.base import Watcher


def _discover_watchers(track: str = "bounty") -> list:
    """Find every Watcher subclass in the watcher modules (any name).

    ``track`` selects the adapter: "bounty" (default, the frozen #1
    submission — xe, makefun, freemint), "clipper" (#2 Open Track
    adapter — the clipper watcher only) or "claim" (#3 Browser Agent
    adapter — the claim checker only). The default path is untouched
    by the adapters; each adapter path reuses the same run loop,
    registry, triage, trace and kill switch.
    """
    if track == "clipper":
        from bounty_watch.watchers import clipper

        return [clipper.ClipperWatcher()]

    if track == "claim":
        from bounty_watch.watchers import claim

        return [claim.ClaimWatcher()]

    from bounty_watch.watchers import freemint, makefun, xe

    found = []
    for mod in (xe, makefun, freemint):
        for name in dir(mod):
            obj = getattr(mod, name)
            if (
                isinstance(obj, type)
                and issubclass(obj, Watcher)
                and obj is not Watcher
            ):
                found.append(obj())
    # Stable order: xe, makefun, freemint.
    order = {"xe": 0, "makefun": 1, "freemint": 2}
    found.sort(key=lambda w: order.get(getattr(w, "name", ""), 99))
    return found


def run(config, trace: Trace, track: str = "bounty") -> dict:
    """Execute one pass. Returns a summary dict (also written to report.md)."""
    sources = {
        "clipper": ["clipper"],
        "claim": ["claim"],
    }.get(track, ["xe", "makefun", "freemint"])
    kill = KillSwitch(config.kill_file)
    kill.check()
    trace.run_start(config.mode, sources)

    registry = Registry(config.registry_path)
    seed_path = Path(__file__).resolve().parent.parent / "fixtures" / "duplicates_seed.json"
    if getattr(config, "_seed", True) and seed_path.exists():
        try:
            registry.seed(seed_path)
        except Exception as exc:  # seeding must never kill a run
            trace.error("registry.seed", str(exc))

    summary = {
        "mode": config.mode,
        "seen": 0,
        "new": 0,
        "duplicates": 0,
        "pursue": 0,
        "watch": 0,
        "skip": 0,
        "drafts": 0,
        "draft_files": [],
    }

    items: list[Item] = []
    for watcher in _discover_watchers(track):
        kill.check()
        trace.event("watcher_start", {"watcher": watcher.name})
        try:
            found = watcher.fetch(config, trace)
        except KillSwitchEngaged:
            raise
        except Exception as exc:  # a watcher must never kill the run
            trace.error(watcher.name, str(exc))
            found = []
        found = (found or [])[: config.max_items_per_source]
        trace.event(
            "watcher_result",
            {"watcher": watcher.name, "count": len(found),
             "ids": [it.id for it in found]},
        )
        items.extend(found)

    summary["seen"] = len(items)

    for item in items:
        kill.check()
        dup, reason = registry.is_duplicate(item)
        if dup:
            summary["duplicates"] += 1
            summary["skip"] += 1
            trace.event("dedup_decision", {"id": item.id, "duplicate": True, "reason": reason})
            registry.record(item, "skip")
            continue
        result = triage(item, registry)
        trace.event("triage_result", result.to_dict())
        summary["new"] += 1
        summary[result.verdict] = summary.get(result.verdict, 0) + 1
        registry.record(item, result.verdict)
        if result.verdict in ("pursue", "watch"):
            # #2 Clipper renders a clip brief, #3 Claim checker a claim
            # report; #1 renders a bounty draft. Same writer, same
            # trace event, same DRAFT ONLY discipline.
            if track == "clipper":
                body = render_clip_brief(item, result)
            elif track == "claim":
                body = render_claim_report(item, result)
            else:
                body = render_draft(item, result)
            path = save_draft(trace.run_dir, item, body)
            summary["drafts"] += 1
            summary["draft_files"].append(str(path))
            trace.event("draft_created", {"id": item.id, "path": str(path)})

    trace.run_end(summary)
    return summary


def _write_report(run_dir: Path, summary: dict, track: str = "bounty") -> Path:
    titles = {
        "clipper": "Clipper — run report",
        "claim": "Claim Checker — run report",
    }
    title = titles.get(track, "Bounty Watch — run report")
    lines = [
        f"# {title}",
        "",
        f"- Mode: {summary['mode']}",
        f"- Items seen: {summary['seen']} (new {summary['new']}, duplicates {summary['duplicates']})",
        f"- Triage: pursue {summary['pursue']}, watch {summary['watch']}, skip {summary['skip']}",
        f"- Drafts written: {summary['drafts']}",
        "",
    ]
    for f in summary["draft_files"]:
        lines.append(f"- {f}")
    path = run_dir / "report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bounty-watch")
    parser.add_argument("--mock", action="store_true", help="mock mode (default)")
    parser.add_argument("--live", action="store_true",
                        help="live mode (needs KEENABLE_API_KEY, except --claim)")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--dashboard", action="store_true", help="serve the monitor after the run")
    parser.add_argument("--no-seed", action="store_true")
    parser.add_argument("--clipper", action="store_true",
                        help="#2 Clipper adapter (Open Track) instead of Bounty Watch")
    parser.add_argument("--claim", action="store_true",
                        help="#3 Claim checker (Browser Agent) instead of Bounty Watch")
    args = parser.parse_args(argv)

    import os

    env = dict(os.environ)
    if args.live:
        env["BOUNTY_WATCH_MODE"] = "live"
    elif args.mock:
        env["BOUNTY_WATCH_MODE"] = "mock"
    if args.data_dir:
        env["BOUNTY_WATCH_DATA_DIR"] = args.data_dir
    # Track first: the #3 live sources (public RPC + public page) do
    # not use Keenable, so a live claim run must not demand its key.
    track = "bounty"
    if args.claim:
        track = "claim"
    elif args.clipper:
        track = "clipper"
    try:
        config = load_config(env, needs_keenable=(track != "claim"))
    except ValueError as exc:
        print(f"bounty-watch: {exc}", file=sys.stderr)
        return 2
    config._seed = not args.no_seed

    trace = Trace(config.run_dir)
    try:
        summary = run(config, trace, track)
    except KillSwitchEngaged as exc:
        trace.event("kill_switch", {"reason": str(exc)})
        trace.run_end({"stopped": True, "reason": str(exc)})
        print(f"bounty-watch: STOPPED by kill switch ({exc})", file=sys.stderr)
        return 130
    finally:
        trace.close()

    report = _write_report(trace.run_dir, summary, track)
    print(f"bounty-watch: mode={summary['mode']} seen={summary['seen']} "
          f"new={summary['new']} dup={summary['duplicates']} "
          f"pursue={summary['pursue']} watch={summary['watch']} "
          f"skip={summary['skip']} drafts={summary['drafts']}")
    print(f"bounty-watch: report {report}")
    print(f"bounty-watch: trace {trace.path}")

    if args.dashboard:
        from bounty_watch.dashboard.app import serve

        print(f"bounty-watch: dashboard at http://127.0.0.1:{config.dash_port}/")
        serve(config.data_dir, config.dash_port, config.kill_file)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
