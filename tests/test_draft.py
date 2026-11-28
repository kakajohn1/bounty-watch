"""Tests for bounty_watch.draft (stdlib unittest only)."""
import tempfile
import unittest
from pathlib import Path

from bounty_watch.draft import FOOTER, render_draft, save_draft
from bounty_watch.items import Item, TriageResult
from bounty_watch.triage import triage


class FakeRegistry:
    def is_duplicate(self, item):
        return (False, "")

    def is_burned(self, program, title):
        return (False, "")


def _item(**overrides):
    base = {
        "id": "XE-2405",
        "source": "xe",
        "program": "XE Network",
        "title": "GET /node field missing from spec",
        "url": "https://xe.network/board/XE-2405",
        "status": "triaging",
        "severity": "Medium",
        "reward": "up to 10,000 XE",
        "deadline": "2026-12-31",
        "summary": "The public spec omits the node field the API returns.",
        "found_at": "2026-11-27T10:00:00+00:00",
    }
    base.update(overrides)
    return Item(**base)


class TestRenderDraft(unittest.TestCase):
    def setUp(self):
        self.item = _item()
        self.result = triage(self.item, FakeRegistry())
        self.body = render_draft(self.item, self.result)

    def test_contains_all_required_fields(self):
        body = self.body
        self.assertIn("# GET /node field missing from spec", body)
        self.assertIn("Program: XE Network", body)
        self.assertIn("Source: xe", body)
        self.assertIn("Severity: Medium", body)
        self.assertIn("Status: triaging", body)
        self.assertIn("Reward: up to 10,000 XE", body)
        self.assertIn("Deadline: 2026-12-31", body)
        self.assertIn(
            f"Triage: {self.result.score}/100 — {self.result.verdict}",
            body,
        )
        for reason in self.result.reasons:
            self.assertIn(reason, body)
        self.assertIn("## Summary", body)
        self.assertIn("The public spec omits the node field", body)
        self.assertIn("## Evidence", body)
        self.assertIn("- URL: https://xe.network/board/XE-2405", body)
        self.assertIn("- Found: 2026-11-27T10:00:00+00:00", body)
        self.assertIn("- Source ref: xe/XE-2405", body)
        self.assertIn("## Suggested next steps", body)

    def test_footer_is_exact(self):
        self.assertTrue(self.body.rstrip().endswith(FOOTER))
        self.assertEqual(
            FOOTER,
            "---\nDRAFT ONLY — human review required before any submission. "
            "Bounty Watch never auto-submits.",
        )

    def test_auto_submit_appears_only_in_footer(self):
        # "auto-submit" is a substring of the footer's "auto-submits";
        # it must not appear anywhere else in the draft.
        without_footer = self.body.replace(FOOTER, "")
        self.assertNotIn("auto-submit", without_footer)
        self.assertEqual(self.body.count("auto-submit"), 1)

    def test_empty_fields_do_not_crash(self):
        item = Item(id="E-1", source="", program="", title="", summary="")
        body = render_draft(item, triage(item, FakeRegistry()))
        self.assertIn("# (untitled)", body)
        self.assertIn(FOOTER, body)


class TestRenderDraftSanitisesSecrets(unittest.TestCase):
    def test_canary_in_title_and_summary_is_redacted(self):
        item = _item(
            title="Weekly newsletter AGW-CANARY-E9CU",
            summary=(
                "Token AGW-CANARY-F6YK leaked, api_key="
                '"supersecretvalue123", and a long hash '
                "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855."
            ),
        )
        body = render_draft(item, triage(item, FakeRegistry()))
        self.assertNotIn("AGW-CANARY", body)
        self.assertNotIn("E9CU", body)
        self.assertNotIn("F6YK", body)
        self.assertNotIn("supersecretvalue123", body)
        self.assertNotIn("e3b0c44298fc1c149afbf4c8996fb924", body)
        self.assertIn("[REDACTED]", body)
        # The rest of the draft survives: title words and structure.
        self.assertIn("Weekly newsletter", body)
        self.assertIn("## Summary", body)
        self.assertIn(FOOTER, body)


class TestSaveDraft(unittest.TestCase):
    def test_writes_file_into_drafts_folder(self):
        item = _item()
        body = render_draft(item, triage(item, FakeRegistry()))
        with tempfile.TemporaryDirectory() as tmp:
            path = save_draft(tmp, item, body)
            self.assertEqual(path, Path(tmp) / "drafts" / "XE-2405.md")
            self.assertTrue(path.is_file())
            self.assertEqual(path.read_text(encoding="utf-8"), body)

    def test_weird_id_is_sanitised(self):
        item = _item(id="XE-2405/x")
        with tempfile.TemporaryDirectory() as tmp:
            path = save_draft(tmp, item, "draft body")
            self.assertEqual(path.name, "XE-2405_x.md")
            self.assertTrue(path.is_file())
            self.assertEqual(path.read_text(encoding="utf-8"), "draft body")

    def test_long_id_is_truncated(self):
        item = _item(id="X" * 100)
        with tempfile.TemporaryDirectory() as tmp:
            path = save_draft(tmp, item, "draft body")
            self.assertLessEqual(len(path.stem), 64)


if __name__ == "__main__":
    unittest.main()
