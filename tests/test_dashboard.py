"""Tests for the Bounty Watch dashboard (stdlib unittest only)."""

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from bounty_watch.dashboard.app import latest_run_dir, load_run_summary, make_handler
from http.server import ThreadingHTTPServer


class DashboardTest(unittest.TestCase):
    def test_latest_run_dir_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "runs").mkdir()
            self.assertIsNone(latest_run_dir(data_dir))
            # no runs/ folder at all
            self.assertIsNone(latest_run_dir(Path(tmp) / "nope"))

    def test_load_run_summary_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            summary = load_run_summary(data_dir)
            self.assertEqual(summary["run_dir"], "")
            self.assertEqual(summary["report"], "")
            self.assertEqual(summary["trace"], [])
            self.assertEqual(summary["items"], [])
            self.assertFalse(summary["kill_active"])

    def test_server_health_index_and_kill(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            kill_file = data_dir / "STOP"
            # seed one run so / has something to show
            run_dir = data_dir / "runs" / "20261128T000000Z"
            run_dir.mkdir(parents=True)
            events = [
                {"ts": "2026-11-28T00:00:00Z", "kind": "run_start",
                 "data": {"mode": "mock", "sources": ["xe"]}},
                {"ts": "2026-11-28T00:00:01Z", "kind": "watcher_result",
                 "data": {"items": [
                     {"id": "xe-1", "source": "xe", "program": "XE",
                      "title": "Test <b>item</b>", "score": 75,
                      "verdict": "pursue"}]}},
            ]
            (run_dir / "trace.jsonl").write_text(
                "\n".join(json.dumps(e) for e in events), encoding="utf-8")
            (run_dir / "report.md").write_text("# Run report\n", encoding="utf-8")

            handler = make_handler(data_dir, kill_file)
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(base + "/health") as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(json.loads(resp.read()), {"ok": True})
                with urllib.request.urlopen(base + "/") as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8")
                    self.assertIn("Bounty Watch", body)
                    self.assertIn("ACTIVE", body)
                    # data must be HTML-escaped, not rendered raw
                    self.assertIn("Test &lt;b&gt;item&lt;/b&gt;", body)
                    self.assertNotIn("<b>item</b>", body)
                with urllib.request.urlopen(base + "/trace") as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(len(json.loads(resp.read())), 2)
                # POST /kill creates the STOP file and redirects to /
                req = urllib.request.Request(base + "/kill", data=b"", method="POST")
                with urllib.request.urlopen(req) as resp:
                    self.assertEqual(resp.status, 200)  # followed 303 to /
                self.assertTrue(kill_file.exists())
                with urllib.request.urlopen(base + "/") as resp:
                    self.assertIn("ENGAGED", resp.read().decode("utf-8"))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                if kill_file.exists():
                    kill_file.unlink()


if __name__ == "__main__":
    unittest.main()
