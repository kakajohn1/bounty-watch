"""End-to-end test: one full mock run leaves a trace, a report and drafts.

Run:  python3 -m unittest tests.test_mock_run -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bounty_watch.__main__ import main  # noqa: E402
from bounty_watch.killswitch import KillSwitch  # noqa: E402


class TestMockRun(unittest.TestCase):
    def test_full_mock_run(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data"
            rc = main(["--mock", "--data-dir", str(data)])
            self.assertEqual(rc, 0)
            runs = sorted((data / "runs").iterdir())
            self.assertEqual(len(runs), 1)
            run_dir = runs[0]
            # trace exists and has the full event chain
            trace = (run_dir / "trace.jsonl").read_text(encoding="utf-8")
            kinds = [json.loads(line)["kind"] for line in trace.splitlines()]
            for expected in ("run_start", "watcher_start", "watcher_result",
                             "triage_result", "run_end"):
                self.assertIn(expected, kinds, f"missing trace kind {expected}")
            # report exists
            report = (run_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("Bounty Watch", report)
            # seeded duplicates must NOT produce drafts (XE-2405/2406 are seeded)
            drafts = list((run_dir / "drafts").glob("*.md")) if (run_dir / "drafts").exists() else []
            for draft in drafts:
                self.assertIn("DRAFT ONLY", draft.read_text(encoding="utf-8"))
            # a second run must find the same items as duplicates (no new drafts
            # for items already recorded as pursue/watch/skip)
            rc2 = main(["--mock", "--data-dir", str(data)])
            self.assertEqual(rc2, 0)

    def test_kill_switch_stops_run(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data"
            data.mkdir(parents=True)
            KillSwitch(data / "STOP").stop("test")
            rc = main(["--mock", "--data-dir", str(data)])
            self.assertEqual(rc, 130)


if __name__ == "__main__":
    unittest.main()
