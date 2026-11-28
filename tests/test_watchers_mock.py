"""Mock-mode tests for the Bounty Watch watchers.

Runs all three watchers against their fixtures (mode="mock") and checks:
  * each watcher returns >= 1 Item, all with id / source / program / title;
  * mock mode performs NO network call — proven by the fact that
    KeenableClient raises without a key, and the mock config carries no
    key at all, yet every watcher still returns fixture data;
  * an engaged kill switch makes fetch() raise KillSwitchEngaged;
  * max_items_per_source is honoured.

Stdlib unittest only. Run from the repo root:
    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bounty_watch.config import Config  # noqa: E402
from bounty_watch.keenable import KeenableClient, KeenableError  # noqa: E402
from bounty_watch.killswitch import KillSwitch, KillSwitchEngaged  # noqa: E402
from bounty_watch.trace import Trace  # noqa: E402
from bounty_watch.watchers.freemint import FreemintWatcher  # noqa: E402
from bounty_watch.watchers.makefun import MakefunWatcher  # noqa: E402
from bounty_watch.watchers.xe import XEWatcher  # noqa: E402

WATCHERS = [
    (XEWatcher(), "xe", {"XE-2405", "XE-2406", "XE-16711", "XE-17464"}),
    (MakefunWatcher(), "makefun", {"makefun-tiny-chess-01", "makefun-token-launch-radar-01"}),
    (FreemintWatcher(), "freemint", {"freemint-zns-airdrops", "freemint-giwa-testnet", "freemint-robinhood-testnet"}),
]


class WatcherMockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.config = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir)
        self.trace = Trace(self.data_dir / "runs" / "test")

    def tearDown(self):
        self.trace.close()
        self._tmp.cleanup()

    def test_each_watcher_returns_items_with_required_fields(self):
        for watcher, source, expected_ids in WATCHERS:
            with self.subTest(watcher=watcher.name):
                items = watcher.fetch(self.config, self.trace)
                self.assertGreaterEqual(len(items), 1, f"{watcher.name} returned no items")
                self.assertTrue(
                    expected_ids.issubset({i.id for i in items}),
                    f"{watcher.name} missing expected ids: {expected_ids - {i.id for i in items}}",
                )
                for item in items:
                    self.assertTrue(item.id, "Item.id must be non-empty")
                    self.assertEqual(item.source, source)
                    self.assertTrue(item.program, "Item.program must be non-empty")
                    self.assertTrue(item.title, "Item.title must be non-empty")
                    self.assertIsInstance(item.raw, dict)

    def test_mock_does_no_network(self):
        # A keyless KeenableClient cannot make any call at all — it raises
        # before touching the network. The mock config carries no key, so
        # if any watcher tried Keenable it would fail; instead all three
        # return fixture data.
        with self.assertRaises(KeenableError):
            KeenableClient(None)
        with self.assertRaises(KeenableError):
            KeenableClient("")
        for watcher, _, _ in WATCHERS:
            with self.subTest(watcher=watcher.name):
                items = watcher.fetch(self.config, self.trace)
                self.assertGreaterEqual(len(items), 1)

    def test_kill_switch_raises(self):
        KillSwitch(self.config.kill_file).stop("test stop")
        for watcher, _, _ in WATCHERS:
            with self.subTest(watcher=watcher.name):
                with self.assertRaises(KillSwitchEngaged):
                    watcher.fetch(self.config, self.trace)

    def test_max_items_per_source_is_honoured(self):
        small = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir,
                       max_items_per_source=2)
        for watcher, _, _ in WATCHERS:
            with self.subTest(watcher=watcher.name):
                items = watcher.fetch(small, self.trace)
                self.assertLessEqual(len(items), 2)

    def test_error_paths_return_empty_not_raise(self):
        # A watcher whose impl explodes must return [], not raise.
        from bounty_watch.watchers.base import Watcher

        class Boom(Watcher):
            name = "boom"

            def _fetch_impl(self, config, trace):
                raise RuntimeError("boom")

        items = Boom().fetch(self.config, self.trace)
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
