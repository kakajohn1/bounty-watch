"""Tests for the Claim checker adapter (#3 Browser Agent).

The checker reuses the Bounty Watch core — registry dedup, rule
triage, draft writer, trace, kill switch — so these tests check the
adapter itself (watcher, field mapping, claim-report renderer, the
stdlib RPC + CDP browser helpers) plus the end-to-end ``--claim``
run, and guard the frozen #1/#2 runs against any claim item leaking
in.

Stdlib unittest only. Run from the repo root:
    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bounty_watch.__main__ import main  # noqa: E402
from bounty_watch import browser as browser_mod  # noqa: E402
from bounty_watch import rpc as rpc_mod  # noqa: E402
from bounty_watch.claim_report import render_claim_report, short_wallet  # noqa: E402
from bounty_watch.config import Config, load_config  # noqa: E402
from bounty_watch.killswitch import KillSwitch, KillSwitchEngaged  # noqa: E402
from bounty_watch.registry import Registry  # noqa: E402
from bounty_watch.trace import Trace  # noqa: E402
from bounty_watch.triage import triage  # noqa: E402
from bounty_watch.watchers import claim as claim_mod  # noqa: E402
from bounty_watch.watchers.claim import ClaimWatcher, _item_from_check  # noqa: E402

EXPECTED_IDS = {
    "claim-claf-open",
    "claim-ptah-iao-closed",
    "claim-claf-closed",
    "claim-example-open",
}


def _trace_events(run_dir: Path) -> list:
    text = (run_dir / "trace.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _run_end_summary(run_dir: Path) -> dict:
    for event in reversed(_trace_events(run_dir)):
        if event.get("kind") == "run_end":
            return event.get("data") or {}
    return {}


class ClaimWatcherTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.config = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir)
        self.trace = Trace(self.data_dir / "runs" / "test")
        self.watcher = ClaimWatcher()

    def tearDown(self):
        self.trace.close()
        self._tmp.cleanup()

    def test_returns_four_targets_with_required_fields(self):
        items = self.watcher.fetch(self.config, self.trace)
        self.assertEqual(len(items), 4)
        self.assertEqual({i.id for i in items}, EXPECTED_IDS)
        for item in items:
            self.assertEqual(item.source, "claim")
            self.assertTrue(item.program, "Item.program must be non-empty")
            self.assertTrue(item.title, "Item.title must be non-empty")
            self.assertIsInstance(item.raw, dict)
            self.assertIn("claim_state", item.raw)
            self.assertIn("claimable", item.raw)
            self.assertIn("wallet", item.raw)

    def test_same_target_different_states_have_distinct_urls(self):
        items = {i.id: i for i in self.watcher.fetch(self.config, self.trace)}
        opened = items["claim-claf-open"]
        closed = items["claim-claf-closed"]
        self.assertNotEqual(opened.url, closed.url)
        self.assertIn("#state=open", opened.url)
        self.assertIn("#state=closed", closed.url)

    def test_mock_touches_neither_browser_nor_rpc(self):
        # The mock path must work with the browser and the RPC both
        # made to explode: it reads the fixture only.
        with mock.patch.object(claim_mod, "read_page", side_effect=RuntimeError("no browser")), \
             mock.patch.object(claim_mod, "check_target_rpc", side_effect=RuntimeError("no rpc")):
            items = self.watcher.fetch(self.config, self.trace)
        self.assertEqual(len(items), 4)

    def test_kill_switch_raises(self):
        KillSwitch(self.config.kill_file).stop("test stop")
        with self.assertRaises(KillSwitchEngaged):
            self.watcher.fetch(self.config, self.trace)

    def test_max_items_per_source_is_honoured(self):
        small = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir,
                       max_items_per_source=2)
        items = self.watcher.fetch(small, self.trace)
        self.assertEqual(len(items), 2)

    def test_unknown_target_is_ignored(self):
        self.assertIsNone(_item_from_check({"target": "nope", "state": "open"}))


class ClaimTriageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.config = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir)
        self.trace = Trace(self.data_dir / "runs" / "test")
        self.items = {i.id: i for i in ClaimWatcher().fetch(self.config, self.trace)}

    def tearDown(self):
        self.trace.close()
        self._tmp.cleanup()

    def test_open_with_claimable_is_pursue(self):
        registry = Registry(self.data_dir / "registry.db")
        result = triage(self.items["claim-claf-open"], registry)
        self.assertEqual(result.score, 65)
        self.assertEqual(result.verdict, "pursue")
        registry.close()

    def test_open_with_nothing_claimable_is_watch(self):
        registry = Registry(self.data_dir / "registry.db")
        result = triage(self.items["claim-example-open"], registry)
        self.assertEqual(result.score, 35)
        self.assertEqual(result.verdict, "watch")
        registry.close()

    def test_closed_claim_is_skip(self):
        registry = Registry(self.data_dir / "registry.db")
        for item_id in ("claim-claf-closed", "claim-ptah-iao-closed"):
            result = triage(self.items[item_id], registry)
            self.assertEqual(result.score, 0)
            self.assertEqual(result.verdict, "skip")
        registry.close()

    def test_state_change_is_not_a_duplicate(self):
        registry = Registry(self.data_dir / "registry.db")
        closed = self.items["claim-claf-closed"]
        opened = self.items["claim-claf-open"]
        registry.record(closed, "skip")
        is_dup, _ = registry.is_duplicate(opened)
        self.assertFalse(is_dup, "closed -> open must be a new item, not a dup")
        registry.close()

    def test_same_state_recheck_is_a_duplicate(self):
        registry = Registry(self.data_dir / "registry.db")
        item = self.items["claim-claf-open"]
        registry.record(item, "pursue")
        is_dup, reason = registry.is_duplicate(item)
        self.assertTrue(is_dup)
        self.assertIn("duplicate", reason)
        registry.close()


class ClaimReportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.config = Config(mode="mock", keenable_api_key=None, data_dir=self.data_dir)
        self.trace = Trace(self.data_dir / "runs" / "test")
        self.items = {i.id: i for i in ClaimWatcher().fetch(self.config, self.trace)}

    def tearDown(self):
        self.trace.close()
        self._tmp.cleanup()

    def _report(self, item_id):
        registry = Registry(self.data_dir / "registry.db")
        result = triage(self.items[item_id], registry)
        registry.close()
        return render_claim_report(self.items[item_id], result)

    def test_open_report_has_status_claimable_and_action(self):
        report = self._report("claim-claf-open")
        self.assertIn("CLAF claim is open", report)
        self.assertIn("16,666.6 $CLAF", report)
        self.assertIn("2 Eyes", report)
        self.assertIn("8,333.3 $CLAF per Eye", report)
        self.assertIn("Status: open", report)
        self.assertIn("A claim is open and something is claimable", report)
        self.assertIn("DRAFT ONLY", report)
        self.assertIn("never claims, signs, or spends", report)
        self.assertIn("never asks for one", report)

    def test_closed_report_says_no_action_needed(self):
        report = self._report("claim-claf-closed")
        self.assertIn("Status: closed", report)
        self.assertIn("not open", report)
        self.assertIn("No action needed", report)
        self.assertIn("DRAFT ONLY", report)

    def test_wallet_is_shown_truncated_never_full(self):
        report = self._report("claim-claf-open")
        self.assertIn("0xB6B0", report)
        self.assertIn("cD77", report)
        self.assertNotIn("0xB6B0524d2a6E2D8643F98e7Afc3E7F20240CcD77", report)

    def test_report_redacts_planted_token(self):
        from bounty_watch.items import Item, TriageResult

        item = Item(
            id="claim-test-open", source="claim", program="CLAF",
            title="CLAF claim is open — 1 $CLAF claimable",
            url="https://claim.claf.markets#state=open", status="open",
            severity="High", reward="1 $CLAF",
            summary="Chat pasted a token on the page: AGW-CANARY-CLAIM9",
            raw={"target": "claf", "name": "Claf Eye $CLAF claim",
                 "claim_page": "https://claim.claf.markets",
                 "wallet": "0xB6B0524d2a6E2D8643F98e7Afc3E7F20240CcD77",
                 "claim_state": "open", "claimable": "1 $CLAF",
                 "page_says_not_open": False, "rpc_checked": False},
        )
        result = TriageResult(item_id=item.id, score=65, verdict="pursue",
                              reasons=["severity High (+30)"])
        report = render_claim_report(item, result)
        self.assertIn("[REDACTED]", report)
        self.assertNotIn("AGW-CANARY-CLAIM9", report)

    def test_short_wallet(self):
        self.assertEqual(
            short_wallet("0xB6B0524d2a6E2D8643F98e7Afc3E7F20240CcD77"),
            "0xB6B0…cD77",
        )
        self.assertEqual(short_wallet("not-an-address"), "not-an-address")
        self.assertEqual(short_wallet(""), "")


class RpcTests(unittest.TestCase):
    def test_format_units(self):
        self.assertEqual(rpc_mod.format_units(0), "0")
        self.assertEqual(rpc_mod.format_units(1000000000000000000), "1")
        self.assertEqual(rpc_mod.format_units(500000000000000000), "0.5")
        self.assertEqual(rpc_mod.format_units(16666600000000000000000), "16666.6")
        self.assertEqual(rpc_mod.format_units(8333300000000000000000), "8333.3")
        self.assertEqual(rpc_mod.format_units(None), "")
        self.assertEqual(rpc_mod.format_units("nope"), "")
        self.assertEqual(rpc_mod.format_units(-5), "")

    def _fake_urlopen(self, payload):
        class FakeResponse:
            def __init__(self, data):
                self._data = data

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return FakeResponse(json.dumps(payload).encode())

    def test_eth_call_uint_decodes(self):
        payload = {"jsonrpc": "2.0", "id": 1, "result": "0x02"}
        with mock.patch.object(rpc_mod.urllib.request, "urlopen",
                               return_value=self._fake_urlopen(payload)):
            self.assertEqual(
                rpc_mod.eth_call_uint("https://bsc-dataseed1.binance.org/",
                                      "0x" + "11" * 20, "0x47535d7b"),
                2,
            )

    def test_eth_call_uint_returns_none_on_rpc_error(self):
        payload = {"jsonrpc": "2.0", "id": 1,
                   "error": {"code": -32000, "message": "revert"}}
        with mock.patch.object(rpc_mod.urllib.request, "urlopen",
                               return_value=self._fake_urlopen(payload)):
            self.assertIsNone(
                rpc_mod.eth_call_uint("https://bsc-dataseed1.binance.org/",
                                      "0x" + "11" * 20, "0x47535d7b")
            )

    def test_eth_call_uint_returns_none_on_empty_return(self):
        payload = {"jsonrpc": "2.0", "id": 1, "result": "0x"}
        with mock.patch.object(rpc_mod.urllib.request, "urlopen",
                               return_value=self._fake_urlopen(payload)):
            self.assertIsNone(
                rpc_mod.eth_call_uint("https://bsc-dataseed1.binance.org/",
                                      "0x" + "11" * 20, "0x47535d7b")
            )

    def test_eth_call_uint_refuses_off_allow_list_host(self):
        payload = {"jsonrpc": "2.0", "id": 1, "result": "0x01"}
        with mock.patch.object(rpc_mod.urllib.request, "urlopen",
                               return_value=self._fake_urlopen(payload)) as opened:
            self.assertIsNone(
                rpc_mod.eth_call_uint("https://evil.example/rpc",
                                      "0x" + "11" * 20, "0x47535d7b")
            )
            opened.assert_not_called()

    def test_check_target_rpc_partial_failure(self):
        # isOpen answers, claimable reverts: the target still yields a
        # usable (partial) check instead of crashing.
        calls = {"n": 0}

        def fake_call(rpc_url, to, data, timeout=20):
            calls["n"] += 1
            if data.startswith("0x47535d7b"):
                return 0  # isOpen false
            return None

        with mock.patch.object(rpc_mod, "eth_call_uint", side_effect=fake_call):
            out = rpc_mod.check_target_rpc(
                "https://bsc-dataseed1.binance.org/",
                {"wallet": "0x" + "22" * 20,
                 "presale": "0x" + "33" * 20, "nft": None, "token": None},
            )
        self.assertEqual(out["is_open"], False)
        self.assertIsNone(out["claimable"])
        self.assertTrue(out["checked"])

    def test_live_claim_run_needs_no_keenable_key(self):
        config = load_config({"BOUNTY_WATCH_MODE": "live"}, needs_keenable=False)
        self.assertEqual(config.mode, "live")
        self.assertIsNone(config.keenable_api_key)
        with self.assertRaises(ValueError):
            load_config({"BOUNTY_WATCH_MODE": "live"}, needs_keenable=True)


class BrowserTests(unittest.TestCase):
    def test_html_to_text(self):
        html_doc = (
            "<html><head><title>T</title><style>.x{}</style></head>"
            "<body><script>var a=1;</script><h1>Hello</h1><p>Not open yet</p>"
            "</body></html>"
        )
        text = browser_mod.html_to_text(html_doc)
        self.assertIn("Hello", text)
        self.assertIn("Not open yet", text)
        self.assertNotIn("var a=1", text)
        self.assertNotIn("<h1>", text)

    def test_websocket_framing_round_trip(self):
        # Drive the stdlib WS client over a socketpair: the "server"
        # side reads one masked client frame and answers unmasked.
        client_sock, server_sock = socket.socketpair()
        try:
            ws = browser_mod._WebSocket(client_sock, timeout=5)
            ws.send_text('{"id": 1, "method": "Page.enable"}')
            raw = server_sock.recv(4096)
            self.assertEqual(raw[0], 0x81, "client must send a FIN text frame")
            self.assertTrue(raw[1] & 0x80, "client frames must be masked")
            length = raw[1] & 0x7F
            mask = raw[2:6]
            masked = raw[6:6 + length]
            decoded = bytes(b ^ mask[i % 4] for i, b in enumerate(masked))
            self.assertEqual(decoded, b'{"id": 1, "method": "Page.enable"}')
            reply = b'{"id": 1, "result": {}}'
            server_sock.sendall(bytes([0x81, len(reply)]) + reply)
            self.assertEqual(ws.recv_text(), '{"id": 1, "result": {}}')
        finally:
            client_sock.close()
            server_sock.close()

    def test_cdp_read_page_returns_none_when_endpoint_dead(self):
        page = browser_mod.cdp_read_page("http://127.0.0.1:59999", "https://claim.claf.markets")
        self.assertIsNone(page)

    def test_read_page_refuses_off_allow_list_url(self):
        page = browser_mod.read_page("https://evil.example/claim")
        self.assertIsNone(page)

    def test_dump_dom_returns_none_without_a_browser_binary(self):
        page = browser_mod.dump_dom_read_page(
            "https://claim.claf.markets", chrome_bin="/nonexistent/chrome"
        )
        self.assertIsNone(page)


class ClaimLiveLogicTests(unittest.TestCase):
    """State logic of the live check, with RPC + browser stubbed."""

    def _stub_rpc(self, **overrides):
        base = {"is_open": None, "claimable": None, "decimals": 18,
                "nft_balance": None, "token_balance": None, "checked": True}
        base.update(overrides)
        return base

    def test_open_state_from_rpc(self):
        target = claim_mod.TARGETS[0]  # CLAF
        with tempfile.TemporaryDirectory() as td:
            trace = Trace(Path(td) / "runs" / "t")
            with mock.patch.object(
                claim_mod, "check_target_rpc",
                return_value=self._stub_rpc(is_open=True, claimable=16666600000000000000000,
                                            nft_balance=2),
            ), mock.patch.object(claim_mod, "read_page", return_value={"title": "Claim", "text": "Claim your $CLAF"}):
                check = claim_mod._check_target_live(
                    target, "https://bsc-dataseed1.binance.org/", trace
                )
            trace.close()
        self.assertEqual(check["state"], "open")
        self.assertEqual(check["claimable"], "16666.6 $CLAF")
        self.assertEqual(check["held"], "2 Eyes")
        self.assertTrue(check["claimable_gt_zero"])
        self.assertFalse(check["page_says_not_open"])

    def test_closed_state_from_rpc(self):
        target = claim_mod.TARGETS[0]  # CLAF
        with tempfile.TemporaryDirectory() as td:
            trace = Trace(Path(td) / "runs" / "t")
            with mock.patch.object(
                claim_mod, "check_target_rpc",
                return_value=self._stub_rpc(is_open=False, claimable=0, nft_balance=2),
            ), mock.patch.object(claim_mod, "read_page", return_value={"title": "Claim", "text": "Not open yet"}):
                check = claim_mod._check_target_live(
                    target, "https://bsc-dataseed1.binance.org/", trace
                )
            trace.close()
        self.assertEqual(check["state"], "closed")
        self.assertEqual(check["claimable"], "0 $CLAF")
        self.assertTrue(check["page_says_not_open"])

    def test_no_signal_returns_none(self):
        target = claim_mod.TARGETS[0]  # CLAF
        with tempfile.TemporaryDirectory() as td:
            trace = Trace(Path(td) / "runs" / "t")
            with mock.patch.object(
                claim_mod, "check_target_rpc", return_value=self._stub_rpc(checked=False),
            ), mock.patch.object(claim_mod, "read_page", return_value=None):
                check = claim_mod._check_target_live(
                    target, "https://bsc-dataseed1.binance.org/", trace
                )
            trace.close()
        self.assertIsNone(check)


class ClaimEndToEndTests(unittest.TestCase):
    def test_full_claim_mock_run(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data"
            rc = main(["--mock", "--claim", "--data-dir", str(data)])
            self.assertEqual(rc, 0)
            runs = sorted((data / "runs").iterdir())
            self.assertEqual(len(runs), 1)
            run_dir = runs[0]

            events = _trace_events(run_dir)
            kinds = [e["kind"] for e in events]
            for expected in ("run_start", "watcher_start", "watcher_result",
                             "triage_result", "run_end"):
                self.assertIn(expected, kinds, f"missing trace kind {expected}")
            sources = [e["data"].get("sources") for e in events if e["kind"] == "run_start"]
            self.assertEqual(sources, [["claim"]])
            watcher_names = {e["data"].get("watcher") for e in events
                             if e["kind"] == "watcher_start"}
            self.assertEqual(watcher_names, {"claim"})

            summary = _run_end_summary(run_dir)
            self.assertEqual(summary["seen"], 4)
            self.assertEqual(summary["new"], 4)
            self.assertEqual(summary["duplicates"], 0)
            self.assertEqual(summary["pursue"], 1)
            self.assertEqual(summary["watch"], 1)
            self.assertEqual(summary["skip"], 2)
            self.assertEqual(summary["drafts"], 2)

            report = (run_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("Claim Checker", report)
            drafts = list((run_dir / "drafts").glob("*.md"))
            self.assertEqual(len(drafts), 2)
            for draft in drafts:
                text = draft.read_text(encoding="utf-8")
                self.assertIn("DRAFT ONLY", text)
                self.assertIn("never claims, signs, or spends", text)

            # Second run: everything is a duplicate, no new drafts.
            rc2 = main(["--mock", "--claim", "--data-dir", str(data)])
            self.assertEqual(rc2, 0)
            runs2 = sorted((data / "runs").iterdir())
            self.assertGreaterEqual(len(runs2), 1)
            summary2 = _run_end_summary(runs2[-1])
            self.assertEqual(summary2["seen"], 4)
            self.assertEqual(summary2["new"], 0)
            self.assertEqual(summary2["duplicates"], 4)
            self.assertEqual(summary2["drafts"], 0)

    def test_claim_kill_switch_stops_run(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data"
            data.mkdir(parents=True)
            KillSwitch(data / "STOP").stop("test")
            rc = main(["--mock", "--claim", "--data-dir", str(data)])
            self.assertEqual(rc, 130)

    def test_default_mock_run_has_no_claim_items(self):
        # Regression guard: the frozen #1 submission path must not pick
        # up the claim watcher.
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
                [i for i in ids if i.startswith("claim-")],
                "default run must not include claim items",
            )

    def test_clipper_mock_run_has_no_claim_items(self):
        # Regression guard: the frozen #2 path must not pick up the
        # claim watcher either.
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data"
            rc = main(["--mock", "--clipper", "--data-dir", str(data)])
            self.assertEqual(rc, 0)
            run_dir = sorted((data / "runs").iterdir())[0]
            ids = []
            for event in _trace_events(run_dir):
                if event.get("kind") == "watcher_result":
                    ids.extend(event["data"].get("ids", []))
            self.assertTrue(ids, "clipper run must still find moments")
            self.assertFalse(
                [i for i in ids if i.startswith("claim-")],
                "clipper run must not include claim items",
            )


if __name__ == "__main__":
    unittest.main()
