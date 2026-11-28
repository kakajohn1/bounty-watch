"""Tests for bounty_watch.registry (stdlib unittest only)."""
import json
import tempfile
import unittest
from pathlib import Path

from bounty_watch.items import Item
from bounty_watch.registry import Registry

REPO = Path(__file__).resolve().parent.parent
SEED = REPO / "fixtures" / "duplicates_seed.json"


def _item(**kw):
    base = dict(
        id="NEW-1",
        source="web",
        program="XE Network",
        title="Brand new finding nobody reported",
        url="",
    )
    base.update(kw)
    return Item(**base)


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.reg = Registry(Path(self._tmp.name) / "test.db")

    def tearDown(self):
        self.reg.close()
        self._tmp.cleanup()

    def test_seed_loads_seen_and_burned_counts(self):
        self.reg.seed(SEED)
        stats = self.reg.stats()
        self.assertEqual(stats["seen_count"], 6)
        self.assertEqual(stats["burned_count"], 8)
        self.assertEqual(
            stats["by_verdict"], {"pursue": 2, "skip": 2, "watch": 2}
        )

    def test_seed_is_idempotent(self):
        self.reg.seed(SEED)
        self.reg.seed(SEED)
        self.assertEqual(self.reg.stats()["seen_count"], 6)
        self.assertEqual(self.reg.stats()["burned_count"], 8)

    def test_is_duplicate_exact_id(self):
        self.reg.seed(SEED)
        dup, reason = self.reg.is_duplicate(_item(id="XE-2405"))
        self.assertTrue(dup)
        self.assertEqual(reason, "duplicate id XE-2405")

    def test_is_duplicate_same_url(self):
        self.reg.record(
            _item(id="U-1", url="https://example.com/finding"), "watch"
        )
        dup, reason = self.reg.is_duplicate(
            _item(id="U-2", url="https://example.com/finding")
        )
        self.assertTrue(dup)
        self.assertEqual(reason, "duplicate url")

    def test_is_duplicate_similar_title(self):
        self.reg.seed(SEED)
        dup, reason = self.reg.is_duplicate(
            _item(id="NEW-9", title="GET /node spec gap in docs")
        )
        self.assertTrue(dup)
        self.assertTrue(reason.startswith("near-duplicate of "))
        self.assertIn("XE-2405", reason)

    def test_is_burned(self):
        self.reg.seed(SEED)
        burned, reason = self.reg.is_burned(
            "XE Network", "XUSD supply not conserved"
        )
        self.assertTrue(burned)
        self.assertIn("XE-4779", reason)

    def test_is_burned_case_insensitive(self):
        self.reg.seed(SEED)
        burned, _ = self.reg.is_burned("xe network", "xusd leak")
        self.assertTrue(burned)

    def test_is_burned_no_match(self):
        self.reg.seed(SEED)
        self.assertEqual(
            self.reg.is_burned("XE Network", "Node sync stalls"), (False, "")
        )

    def test_truly_new_item(self):
        self.reg.seed(SEED)
        self.assertEqual(
            self.reg.is_duplicate(_item()), (False, "")
        )

    def test_record_then_duplicate(self):
        item = _item()
        self.assertEqual(self.reg.is_duplicate(item), (False, ""))
        self.reg.record(item, "pursue")
        dup, reason = self.reg.is_duplicate(item)
        self.assertTrue(dup)
        self.assertEqual(reason, "duplicate id NEW-1")

    def test_stats_counts(self):
        self.reg.record(_item(id="A-1"), "pursue")
        self.reg.record(_item(id="A-2"), "watch")
        self.reg.record(_item(id="A-3"), "pursue")
        stats = self.reg.stats()
        self.assertEqual(stats["seen_count"], 3)
        self.assertEqual(stats["burned_count"], 0)
        self.assertEqual(stats["by_verdict"], {"pursue": 2, "watch": 1})

    def test_weird_input_does_not_crash(self):
        self.assertEqual(self.reg.is_duplicate(None), (False, ""))
        self.assertEqual(self.reg.is_burned(None, None), (False, ""))
        self.assertEqual(self.reg.is_burned("", ""), (False, ""))
        self.assertEqual(self.reg.is_duplicate(_item(title=None)), (False, ""))
        self.reg.record(None, "pursue")
        self.reg.record(_item(id=""), "pursue")
        self.reg.seed(Path("/nonexistent/seed.json"))
        self.assertEqual(self.reg.stats()["seen_count"], 0)


if __name__ == "__main__":
    unittest.main()
