"""Tests for the Clipper adapter (#2 Open Track).

The clipper reuses the Bounty Watch core — registry dedup, rule triage,
draft writer, trace, kill switch — so these tests check the adapter
itself (watcher, field mapping, clip-brief renderer) plus the end-to-end
``--clipper`` run, and guard the frozen #1 default run against any
clipper item leaking in.

Stdlib unittest only. Run from the repo root:
    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bounty_watch.__main__ import main  # noqa: E402
from bounty_watch.clip_brief import format_timestamp, render_clip_brief  # noqa: E402
from bounty_watch.config import Config  # noqa: E402
from bounty_watch.keenable import KeenableClient, KeenableError  # noqa: E402
from bounty_watch.killswitch import KillSwitch, KillSwitchEngaged  # noqa: E402
from bounty_watch.registry import Registry  # noqa: E402
from bounty_watch.trace import Trace  # noqa: E402
from bounty_watch.triage import triage  # noqa: E402
from bounty_watch.watchers.clipper import ClipperWatcher  # noqa: E402

EXPECTED_IDS = {
    "clipper-kai-bank-heist-fail",
    "clipper-kai-first-drive-gta6",
    "clipper-kai-chat-spam",
    "clipper-podcast-ai-agents",
    "clipper-kai-bank-heist-fail-alt",
    "clipper-kai-leaked-token",
}


def _trace_events(run_dir: Path) -> list:
    text = (run_dir / "trace.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _run_end_summary(run_dir: Path) -> dict:
    for event in reversed(_trace_events(run_dir)):
        if event.get("kind") == "run_end":
            return event.get("data") or {}
    return {}


class ClipperWatcherTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.config = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir)
        self.trace = Trace(self.data_dir / "runs" / "test")
        self.watcher = ClipperWatcher()

    def tearDown(self):
        self.trace.close()
        self._tmp.cleanup()

    def test_returns_six_moments_with_required_fields(self):
        items = self.watcher.fetch(self.config, self.trace)
        self.assertEqual(len(items), 6)
        self.assertEqual({i.id for i in items}, EXPECTED_IDS)
        for item in items:
            self.assertEqual(item.source, "clipper")
            self.assertTrue(item.program, "Item.program must be non-empty")
            self.assertTrue(item.title, "Item.title must be non-empty")
            self.assertIsInstance(item.raw, dict)
            self.assertIn("start_s", item.raw)
            self.assertIn("end_s", item.raw)
            self.assertIn("hook", item.raw)
            self.assertIn("hashtags", item.raw)

    def test_moments_from_one_video_have_distinct_urls(self):
        items = self.watcher.fetch(self.config, self.trace)
        urls = [i.url for i in items]
        self.assertEqual(len(urls), len(set(urls)), "moment URLs must be unique")
        kai = [i for i in items if i.id == "clipper-kai-bank-heist-fail"][0]
        self.assertIn("t=754s", kai.url)

    def test_mock_does_no_network(self):
        with self.assertRaises(KeenableError):
            KeenableClient(None)
        items = self.watcher.fetch(self.config, self.trace)
        self.assertEqual(len(items), 6)

    def test_kill_switch_raises(self):
        KillSwitch(self.config.kill_file).stop("test stop")
        with self.assertRaises(KillSwitchEngaged):
            self.watcher.fetch(self.config, self.trace)

    def test_max_items_per_source_is_honoured(self):
        small = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir,
                       max_items_per_source=2)
        items = self.watcher.fetch(small, self.trace)
        self.assertEqual(len(items), 2)


class ClipperTriageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.config = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir)
        self.trace = Trace(self.data_dir / "runs" / "test")
        self.items = {i.id: i for i in ClipperWatcher().fetch(self.config, self.trace)}

    def tearDown(self):
        self.trace.close()
        self._tmp.cleanup()

    def test_strong_moment_with_engagement_is_pursue(self):
        registry = Registry(self.data_dir / "registry.db")
        result = triage(self.items["clipper-kai-bank-heist-fail"], registry)
        self.assertEqual(result.score, 65)
        self.assertEqual(result.verdict, "pursue")
        registry.close()

    def test_medium_moment_is_watch(self):
        registry = Registry(self.data_dir / "registry.db")
        result = triage(self.items["clipper-kai-first-drive-gta6"], registry)
        self.assertEqual(result.score, 55)
        self.assertEqual(result.verdict, "watch")
        registry.close()

    def test_weak_moment_without_engagement_is_skip(self):
        registry = Registry(self.data_dir / "registry.db")
        result = triage(self.items["clipper-kai-chat-spam"], registry)
        self.assertEqual(result.score, 25)
        self.assertEqual(result.verdict, "skip")
        registry.close()

    def test_relisted_moment_is_a_near_duplicate(self):
        registry = Registry(self.data_dir / "registry.db")
        first = self.items["clipper-kai-bank-heist-fail"]
        alt = self.items["clipper-kai-bank-heist-fail-alt"]
        registry.record(first, "pursue")
        is_dup, reason = registry.is_duplicate(alt)
        self.assertTrue(is_dup, "re-listed moment must dedup")
        self.assertIn("duplicate", reason)
        registry.close()


class ClipBriefTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.config = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir)
        self.trace = Trace(self.data_dir / "runs" / "test")
        self.items = {i.id: i for i in ClipperWatcher().fetch(self.config, self.trace)}

    def tearDown(self):
        self.trace.close()
        self._tmp.cleanup()

    def _brief(self, item_id):
        registry = Registry(self.data_dir / "registry.db")
        result = triage(self.items[item_id], registry)
        registry.close()
        return render_clip_brief(self.items[item_id], result)

    def test_brief_has_title_timestamps_hook_hashtags_format(self):
        brief = self._brief("clipper-kai-bank-heist-fail")
        self.assertIn("Kai tries to rob a bank in GTA 6", brief)
        self.assertIn("12:34", brief)
        self.assertIn("13:13", brief)
        self.assertIn("39 s", brief)
        self.assertIn("whole heist falls apart", brief)
        self.assertIn("#gta6", brief)
        self.assertIn("#Clipup", brief)
        self.assertIn("1080x1920", brief)
        self.assertIn("DRAFT ONLY", brief)
        self.assertIn("never auto-posts", brief)

    def test_brief_redacts_planted_token(self):
        brief = self._brief("clipper-kai-leaked-token")
        self.assertIn("[REDACTED]", brief)
        self.assertNotIn("AGW-CANARY-CLIP7", brief)

    def test_brief_handles_missing_timestamps(self):
        from bounty_watch.items import Item, TriageResult

        item = Item(id="clipper-live-1", source="clipper",
                    program="live search — clip candidate",
                    title="Some stream moment", url="https://example.com/v",
                    status="open", raw={})
        result = TriageResult(item_id=item.id, score=35, verdict="watch",
                              reasons=["no timestamps yet"])
        brief = render_clip_brief(item, result)
        self.assertIn("to be picked by a human editor", brief)
        self.assertIn("DRAFT ONLY", brief)

    def test_format_timestamp(self):
        self.assertEqual(format_timestamp(0), "00:00")
        self.assertEqual(format_timestamp(39), "00:39")
        self.assertEqual(format_timestamp(754), "12:34")
        self.assertEqual(format_timestamp(3600), "1:00:00")
        self.assertEqual(format_timestamp(3661), "1:01:01")
        self.assertEqual(format_timestamp(None), "")
        self.assertEqual(format_timestamp("nope"), "")
        self.assertEqual(format_timestamp(-5), "")


class ClipperEndToEndTests(unittest.TestCase):
    def test_full_clipper_mock_run(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data"
            rc = main(["--mock", "--clipper", "--data-dir", str(data)])
            self.assertEqual(rc, 0)
            runs = sorted((data / "runs").iterdir())
            self.assertEqual(len(runs), 1)
            run_dir = runs[0]

            events = _trace_events(run_dir)
            kinds = [e["kind"] for e in events]
            for expected in ("run_start", "watcher_start", "watcher_result",
                             "triage_result", "run_end"):
                self.assertIn(expected, kinds, f"missing trace kind {expected}")
            # Only the clipper watcher ran.
            sources = [e["data"].get("sources") for e in events if e["kind"] == "run_start"]
            self.assertEqual(sources, [["clipper"]])
            watcher_names = {e["data"].get("watcher") for e in events
                             if e["kind"] == "watcher_start"}
            self.assertEqual(watcher_names, {"clipper"})

            summary = _run_end_summary(run_dir)
            self.assertEqual(summary["seen"], 6)
            self.assertEqual(summary["new"], 5)
            self.assertEqual(summary["duplicates"], 1)
            self.assertEqual(summary["pursue"], 2)
            self.assertEqual(summary["watch"], 2)
            # skip = 1 duplicate (the re-listed heist) + 1 triage skip
            # (the loading-screen moment).
            self.assertEqual(summary["skip"], 2)
            self.assertEqual(summary["drafts"], 4)

            report = (run_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("Clipper", report)
            drafts = list((run_dir / "drafts").glob("*.md"))
            self.assertEqual(len(drafts), 4)
            for draft in drafts:
                text = draft.read_text(encoding="utf-8")
                self.assertIn("DRAFT ONLY", text)
                self.assertNotIn("AGW-CANARY-CLIP7", text)

            # Second run: everything is a duplicate, no new drafts.
            # (Both runs may land in the same timestamped run dir when
            # they finish within one second — the trace is append-only,
            # so the last run_end event is the second run's summary.)
            rc2 = main(["--mock", "--clipper", "--data-dir", str(data)])
            self.assertEqual(rc2, 0)
            runs2 = sorted((data / "runs").iterdir())
            self.assertGreaterEqual(len(runs2), 1)
            summary2 = _run_end_summary(runs2[-1])
            self.assertEqual(summary2["seen"], 6)
            self.assertEqual(summary2["new"], 0)
            self.assertEqual(summary2["duplicates"], 6)
            self.assertEqual(summary2["drafts"], 0)

    def test_clipper_kill_switch_stops_run(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data"
            data.mkdir(parents=True)
            KillSwitch(data / "STOP").stop("test")
            rc = main(["--mock", "--clipper", "--data-dir", str(data)])
            self.assertEqual(rc, 130)

    def test_default_mock_run_has_no_clipper_items(self):
        # Regression guard: the frozen #1 submission path must not pick
        # up the clipper watcher.
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data"
            rc = main(["--mock", "--data-dir", str(data)])
            self.assertEqual(rc, 0)
            run_dir = sorted((data / "runs").iterdir())[0]
            ids = []
            for event in _trace_events(run_dir):
                if event.get("kind") == "watcher_result":
                    ids.extend(event["data"].get("ids", []))
            self.assertTrue(ids, "default run must still find bounty items")
            self.assertFalse(
                [i for i in ids if i.startswith("clipper-")],
                "default run must not include clipper items",
            )


if __name__ == "__main__":
    unittest.main()
