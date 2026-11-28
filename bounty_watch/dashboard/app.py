"""Bounty Watch — live monitor dashboard (read-only).

Run:  python -m bounty_watch.dashboard.app
Then open http://127.0.0.1:8765/ in a browser.

The dashboard never submits, signs, or spends anything. Its only write
is the kill-switch file, via the STOP button.
"""

from __future__ import annotations

import html
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from bounty_watch.killswitch import KillSwitch
from bounty_watch.trace import read_trace

try:  # registry.py is built in parallel by another agent; optional here
    from bounty_watch.registry import Registry  # noqa: F401  (import check only)
except ImportError:  # pragma: no cover - registry not present yet
    Registry = None  # type: ignore[assignment]


def latest_run_dir(data_dir: Path) -> Path | None:
    """Newest directory under ``data_dir / "runs"`` by mtime, or None."""
    runs_dir = Path(data_dir) / "runs"
    if not runs_dir.is_dir():
        return None
    dirs = [p for p in runs_dir.iterdir() if p.is_dir()]
    if not dirs:
        return None
    return max(dirs, key=lambda p: p.stat().st_mtime)


def _parse_items(trace: list) -> list:
    """Collect items from watcher_result/triage_result events."""
    items: dict[str, dict] = {}
    order: list[str] = []
    for ev in trace:
        data = ev.get("data") or {}
        kind = ev.get("kind")
        if kind == "watcher_result":
            for raw in data.get("items") or []:
                if not isinstance(raw, dict):
                    continue
                item_id = str(raw.get("id") or raw.get("item_id") or "")
                if not item_id:
                    continue
                item = {
                    "id": item_id,
                    "source": raw.get("source", ""),
                    "program": raw.get("program", ""),
                    "title": raw.get("title", ""),
                    "score": raw.get("score", ""),
                    "verdict": raw.get("verdict", ""),
                }
                if item_id not in items:
                    order.append(item_id)
                items[item_id] = {**items.get(item_id, {}), **item}
        elif kind == "triage_result":
            item_id = str(data.get("item_id") or "")
            if not item_id:
                continue
            triage = {
                "id": item_id,
                "score": data.get("score", ""),
                "verdict": data.get("verdict", ""),
            }
            if item_id not in items:
                order.append(item_id)
                items[item_id] = {
                    "id": item_id,
                    "source": "",
                    "program": "",
                    "title": "",
                    **triage,
                }
            else:
                items[item_id].update(triage)
    return [items[i] for i in order]


def load_run_summary(data_dir) -> dict:
    """Summary of the latest run. Never raises on missing/corrupt data."""
    data_dir = Path(data_dir)
    summary: dict = {
        "run_dir": "",
        "report": "",
        "trace": [],
        "items": [],
        "kill_active": False,
        "mode": "",
        "counts": {"items": 0, "pursue": 0, "watch": 0, "skip": 0},
    }
    try:
        summary["kill_active"] = (data_dir / "STOP").exists()
    except Exception:
        summary["kill_active"] = False
    try:
        run_dir = latest_run_dir(data_dir)
    except Exception:
        run_dir = None
    if run_dir is None:
        return summary
    summary["run_dir"] = str(run_dir)
    try:
        report_path = run_dir / "report.md"
        if report_path.exists():
            summary["report"] = report_path.read_text(encoding="utf-8")
    except Exception:
        summary["report"] = ""
    try:
        trace = read_trace(run_dir / "trace.jsonl", limit=50)
    except Exception:
        trace = []
    summary["trace"] = trace
    try:
        summary["items"] = _parse_items(trace)
    except Exception:
        summary["items"] = []
    counts = {"items": len(summary["items"]), "pursue": 0, "watch": 0, "skip": 0}
    for item in summary["items"]:
        verdict = str(item.get("verdict", "")).lower()
        if verdict in counts:
            counts[verdict] += 1
    summary["counts"] = counts
    for ev in trace:
        if ev.get("kind") == "run_start":
            summary["mode"] = str((ev.get("data") or {}).get("mode", ""))
            break
    return summary


def _render_page(summary: dict) -> str:
    esc = html.escape
    kill_active = summary.get("kill_active", False)
    status = (
        '<span style="color:#c00;font-weight:bold">ENGAGED</span>'
        if kill_active
        else '<span style="color:#090;font-weight:bold">ACTIVE</span>'
    )
    counts = summary.get("counts", {})
    run_dir = esc(str(summary.get("run_dir") or "—"))
    mode = esc(str(summary.get("mode") or "—"))
    report = summary.get("report") or ""

    rows = []
    for item in summary.get("items") or []:
        rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                esc(str(item.get("id", ""))),
                esc(str(item.get("source", ""))),
                esc(str(item.get("program", ""))),
                esc(str(item.get("title", ""))),
                esc(str(item.get("score", ""))),
                esc(str(item.get("verdict", ""))),
            )
        )
    items_table = (
        "<table border=1 cellpadding=4 cellspacing=0>"
        "<tr><th>id</th><th>source</th><th>program</th><th>title</th>"
        "<th>score</th><th>verdict</th></tr>" + "".join(rows) + "</table>"
        if rows
        else "<p>No items yet.</p>"
    )

    trace_lines = []
    for ev in summary.get("trace") or []:
        trace_lines.append(esc(json.dumps(ev, ensure_ascii=False)))
    trace_html = "<pre>" + "\n".join(trace_lines) + "</pre>" if trace_lines else "<p>No trace events yet.</p>"

    report_html = (
        "<h2>Report</h2><pre>" + esc(report) + "</pre>" if report else ""
    )

    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Bounty Watch — live monitor</title>
<style>
body{{font-family:sans-serif;max-width:960px;margin:2em auto;padding:0 1em}}
pre{{background:#f4f4f4;padding:1em;overflow:auto;white-space:pre-wrap}}
button{{font-size:1.2em;padding:.6em 2em;background:#c00;color:#fff;border:0;cursor:pointer}}
table{{border-collapse:collapse}}
</style></head><body>
<h1>Bounty Watch — live monitor</h1>
<p>Kill switch: {status}</p>
<p>Latest run: {run_dir} &nbsp;|&nbsp; Mode: {mode}</p>
<p>Items: {n_items} &nbsp;|&nbsp; Pursue: {n_pursue} &nbsp;|&nbsp; Watch: {n_watch} &nbsp;|&nbsp; Skip: {n_skip}</p>
<form method="post" action="/kill"><button type="submit">STOP</button></form>
<h2>Items</h2>
{items_table}
<h2>Trace (last 50 events)</h2>
{trace_html}
{report_html}
<p><em>Read-only: this dashboard never submits, signs, or spends.</em></p>
</body></html>""".format(
        status=status,
        run_dir=run_dir,
        mode=mode,
        n_items=counts.get("items", 0),
        n_pursue=counts.get("pursue", 0),
        n_watch=counts.get("watch", 0),
        n_skip=counts.get("skip", 0),
        items_table=items_table,
        trace_html=trace_html,
        report_html=report_html,
    )


def make_handler(data_dir: Path, kill_file: Path):
    data_dir = Path(data_dir)
    kill_file = Path(kill_file)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep stdout quiet
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                summary = load_run_summary(data_dir)
                # kill state is live, not cached from the run summary alone
                summary["kill_active"] = kill_file.exists()
                page = _render_page(summary)
                self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/trace":
                summary = load_run_summary(data_dir)
                body = json.dumps(summary.get("trace", []), ensure_ascii=False)
                self._send(200, body.encode("utf-8"), "application/json")
            elif path == "/health":
                self._send(200, b'{"ok": true}', "application/json")
            else:
                self._send(404, b"Not found", "text/plain; charset=utf-8")

        def do_POST(self):
            path = urlparse(self.path).path
            if path == "/kill":
                # Drain request body so the connection stays clean.
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                KillSwitch(kill_file).stop(reason="dashboard")
                self.send_response(303)
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._send(404, b"Not found", "text/plain; charset=utf-8")

    return Handler


def serve(data_dir, port, kill_file) -> ThreadingHTTPServer:
    """Start the dashboard server bound to 127.0.0.1 only. Blocks."""
    data_dir = Path(data_dir)
    kill_file = Path(kill_file)
    handler = make_handler(data_dir, kill_file)
    server = ThreadingHTTPServer(("127.0.0.1", int(port)), handler)
    print(f"Bounty Watch dashboard on http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return server


def main() -> None:
    data_dir = Path(os.environ.get("BOUNTY_WATCH_DATA_DIR", "data"))
    port = int(os.environ.get("BOUNTY_WATCH_DASH_PORT", "8765"))
    kill_file = data_dir / "STOP"
    serve(data_dir, port, kill_file)


if __name__ == "__main__":
    main()
