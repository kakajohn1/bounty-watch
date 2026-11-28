"""Tests for bounty_watch.triage (stdlib unittest only)."""
import unittest
from datetime import datetime, timedelta, timezone

from bounty_watch.draft import FOOTER  # noqa: F401  (kept importable for parity)
from bounty_watch.items import Item, TriageResult
from bounty_watch.triage import triage


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _days_ago_iso(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(
        timespec="seconds"
    )


class FakeRegistry:
    """Minimal stand-in for bounty_watch.registry.Registry."""

    def __init__(self, duplicate=(False, ""), burned=(False, "")):
        self._duplicate = duplicate
        self._burned = burned

    def is_duplicate(self, item):
        return self._duplicate

    def is_burned(self, program, title):
        return self._burned


def _item(**overrides):
    base = {
        "id": "TEST-1",
        "source": "xe",
        "program": "Unknown Program",
        "title": "Some finding",
        "summary": "A plain finding with nothing notable.",
        "status": "",
        "severity": "Medium",
        "reward": None,
        "found_at": _now_iso(),
    }
    base.update(overrides)
    return Item(**base)


class TestTriageDuplicateAndBurned(unittest.TestCase):
    def test_duplicate_scores_zero_and_skips(self):
        registry = FakeRegistry(duplicate=(True, "duplicate id X"))
        result = triage(_item(), registry)
        self.assertEqual(result.score, 0)
        self.assertEqual(result.verdict, "skip")
        self.assertEqual(result.reward_likelihood, "unknown")
        self.assertTrue(any("duplicate: duplicate id X" in r for r in result.reasons))

    def test_burned_scores_zero_and_skips(self):
        registry = FakeRegistry(burned=(True, "already reported, no payout"))
        result = triage(_item(), registry)
        self.assertEqual(result.score, 0)
        self.assertEqual(result.verdict, "skip")
        self.assertTrue(any("burned class:" in r for r in result.reasons))


class TestTriageScoring(unittest.TestCase):
    def test_critical_reward_fresh_known_program_is_pursue(self):
        registry = FakeRegistry()
        item = _item(
            program="XE Network",
            severity="Critical",
            reward="$10,000",
            status="triaging",
            found_at=_now_iso(),
        )
        result = triage(item, registry)
        # 40 severity + 20 reward + 10 known payer + 10 fresh + 5 status = 85
        self.assertGreaterEqual(result.score, 60)
        self.assertEqual(result.verdict, "pursue")
        self.assertEqual(result.reward_likelihood, "high")

    def test_low_old_no_reward_is_skip(self):
        registry = FakeRegistry()
        item = _item(
            program="Unknown Program",
            severity="Low",
            reward=None,
            status="",
            found_at=_days_ago_iso(60),
            title="Old minor note",
            summary="Nothing notable here.",
        )
        result = triage(item, registry)
        # 10 severity + 0 everything else = 10
        self.assertLess(result.score, 30)
        self.assertEqual(result.verdict, "skip")
        self.assertEqual(result.reward_likelihood, "low")

    def test_medium_fresh_no_reward_is_watch(self):
        registry = FakeRegistry()
        item = _item(
            program="Unknown Program",
            severity="Medium",
            reward=None,
            status="",
            found_at=_now_iso(),
            title="Medium finding",
            summary="Worth keeping an eye on.",
        )
        result = triage(item, registry)
        # 20 severity + 10 fresh = 30
        self.assertEqual(result.score, 30)
        self.assertEqual(result.verdict, "watch")

    def test_reasons_name_each_score_component(self):
        result = triage(_item(), FakeRegistry())
        self.assertTrue(result.reasons)
        joined = " ".join(result.reasons).lower()
        for component in ("severity", "reward", "fresh", "status"):
            self.assertIn(component, joined, f"reasons miss component: {component}")

    def test_closed_status_penalised(self):
        item = _item(severity="High", status="closed", found_at=_now_iso())
        result = triage(item, FakeRegistry())
        # 30 severity + 10 fresh - 20 closed = 20 -> skip
        self.assertEqual(result.score, 20)
        self.assertEqual(result.verdict, "skip")
        self.assertTrue(any("(-20)" in r for r in result.reasons))

    def test_empty_and_none_fields_do_not_crash(self):
        item = Item(id="EMPTY-1", source="", program="", title="", summary="")
        item.severity = None
        item.reward = None
        item.found_at = "not-a-date"
        result = triage(item, FakeRegistry())
        self.assertIsInstance(result, TriageResult)
        self.assertEqual(result.reward_likelihood, "unknown")
        self.assertTrue(0 <= result.score <= 100)


if __name__ == "__main__":
    unittest.main()
