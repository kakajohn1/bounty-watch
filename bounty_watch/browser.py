"""Read a rendered page through a LOCAL headless Chromium (#3 Browser Agent).

Why a browser at all: some claim pages block crawlers and only render
their status in JavaScript (the CLAF claim page is one — a plain fetch
sees a shell, the rendered DOM says "Not open yet"). So the checker
drives the same local headless Chrome the project already uses for X
(``~/workspace/chromium-x/launch.sh`` pattern), over its DevTools
protocol, and reads title + visible text only.

Two paths, both stdlib-only, both read-only:
    1. CDP — connect to a running headless Chrome's DevTools endpoint
       (default ``http://127.0.0.1:9223``), navigate, ``Runtime.evaluate``
       ``document.title`` + ``document.body.innerText``. The WebSocket
       client below is a minimal stdlib implementation (handshake +
       masked text frames + ping/pong).
    2. ``--dump-dom`` fallback — when no DevTools endpoint answers,
       run ``google-chrome --headless=new --dump-dom`` once and strip
       the tags. Same rendered DOM, no CDP needed.

The agent never logs in, never connects a wallet, never clicks and
never types: it navigates and reads. The page URL must be on the
allow-list in ``config.py`` (``is_allowed_url`` is checked before any
navigation). Every function returns ``None`` on failure instead of
raising — a dead browser degrades to the on-chain (RPC) check, never
to an invented page state.
"""
from __future__ import annotations

import base64
import html as html_lib
import http.client
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import time
import urllib.error
import urllib.request

from bounty_watch.config import is_allowed_url

DEFAULT_CDP_URL = "http://127.0.0.1:9223"
DEFAULT_WAIT_S = 8


# -- minimal WebSocket client (stdlib only) -------------------------------

class WebSocketError(RuntimeError):
    """Raised when the DevTools WebSocket handshake or framing fails."""


class _WebSocket:
    """A minimal RFC 6455 client: text frames only, client-masked.

    Constructed from an already-connected socket so tests can drive
    it over a ``socketpair`` without a real server.
    """

    def __init__(self, sock: socket.socket, timeout: int = 15):
        self.sock = sock
        self.sock.settimeout(timeout)
        self.buf = b""

    def _read_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WebSocketError("websocket closed by peer")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, payload: str) -> None:
        data = payload.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])  # FIN + text opcode
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + mask + masked)

    def recv_text(self) -> str:
        """Next complete text message; answers pings, skips control frames."""
        message = b""
        while True:
            b1, b2 = self._read_exact(2)
            fin = b1 & 0x80
            op = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            if b2 & 0x80:
                self._read_exact(4)  # a server must not mask; discard if it does
            payload = self._read_exact(length)
            if op == 9:  # ping -> pong (empty, unmasked is fine for a reply)
                self.sock.sendall(bytes([0x8A, 0x00]))
                continue
            if op == 8:
                raise WebSocketError("websocket closed by server")
            if op == 0 or op == 1:  # continuation / text
                message += payload
            if fin:
                return message.decode("utf-8", "replace")


def _ws_connect(ws_url: str, timeout: int = 15) -> _WebSocket:
    """HTTP Upgrade to a DevTools ``ws://`` URL. Raises WebSocketError."""
    rest = ws_url.split("://", 1)[1]
    hostport, _, path = rest.partition("/")
    host, _, port = hostport.partition(":")
    conn = http.client.HTTPConnection(host, int(port or 80), timeout=timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    try:
        conn.putrequest("GET", "/" + path, skip_host=True)
        conn.putheader("Host", hostport)
        conn.putheader("Upgrade", "websocket")
        conn.putheader("Connection", "Upgrade")
        conn.putheader("Sec-WebSocket-Key", key)
        conn.putheader("Sec-WebSocket-Version", "13")
        conn.endheaders()
        resp = conn.getresponse()
        if resp.status != 101:
            raise WebSocketError(f"websocket handshake failed: {resp.status}")
        resp.read()
        return _WebSocket(conn.sock, timeout=timeout)
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise


# -- CDP page read ---------------------------------------------------------

def cdp_read_page(cdp_url: str, url: str, wait_s: int = DEFAULT_WAIT_S):
    """Read ``{title, text}`` of ``url`` through a running headless Chrome.

    Returns None when the endpoint does not answer, has no page
    target, or the evaluation fails. Never raises.
    """
    if not is_allowed_url(url or ""):
        return None
    try:
        with urllib.request.urlopen(
            (cdp_url or DEFAULT_CDP_URL).rstrip("/") + "/json/list",
            timeout=10,
        ) as response:
            targets = json.loads(response.read())
        page = next(t for t in targets if t.get("type") == "page")
        ws = _ws_connect(page["webSocketDebuggerUrl"])
        msg_id = [0]

        def call(method, params=None):
            msg_id[0] += 1
            want = msg_id[0]
            ws.send_text(json.dumps({"id": want, "method": method, "params": params or {}}))
            while True:
                msg = json.loads(ws.recv_text())
                if msg.get("id") == want:
                    if "error" in msg:
                        raise WebSocketError(str(msg["error"]))
                    return msg.get("result", {})

        try:
            call("Page.enable")
            call("Page.navigate", {"url": url})
            time.sleep(max(0, wait_s))
            result = call(
                "Runtime.evaluate",
                {
                    "expression": (
                        "JSON.stringify({title: document.title, "
                        "text: (document.body ? document.body.innerText : '')})"
                    ),
                    "returnByValue": True,
                },
            )
            value = (result.get("result") or {}).get("value")
            data = json.loads(value) if isinstance(value, str) else None
        finally:
            try:
                ws.sock.close()
            except Exception:
                pass
        if not isinstance(data, dict):
            return None
        return {
            "title": str(data.get("title") or ""),
            "text": str(data.get("text") or ""),
        }
    except Exception:
        return None


# -- --dump-dom fallback ----------------------------------------------------

_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_STRIP_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)


def html_to_text(html_doc: str) -> str:
    """Crude HTML -> visible text: drop script/style, strip tags,
    unescape entities, collapse blank lines. Good enough for marker
    searches ("Not open yet"); never presented as a rendered page."""
    if not isinstance(html_doc, str):
        return ""
    text = _TAG_RE.sub(" ", html_doc)
    text = _STRIP_RE.sub(" ", text)
    text = html_lib.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def dump_dom_read_page(url: str, chrome_bin=None, wait_s: int = DEFAULT_WAIT_S):
    """Read ``{title, text}`` via ``google-chrome --dump-dom`` (one shot).

    The browser still renders the page (JavaScript included); there is
    just no live CDP session. The proxy flag is passed only when the
    local relay answers on 127.0.0.1:3129 — this VM reaches the
    internet through it. Returns None on any failure. Never raises.
    """
    if not is_allowed_url(url or ""):
        return None
    binary = chrome_bin or shutil.which("google-chrome") or shutil.which("chrome")
    if not binary:
        return None
    proxy_args = []
    try:
        probe = socket.create_connection(("127.0.0.1", 3129), timeout=2)
        probe.close()
        proxy_args = ["--proxy-server=http://127.0.0.1:3129"]
    except OSError:
        pass
    cmd = [
        binary,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--ignore-certificate-errors",
        f"--virtual-time-budget={int(max(1, wait_s)) * 1000}",
        *proxy_args,
        "--dump-dom",
        url,
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=90
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    title_match = _TITLE_RE.search(proc.stdout)
    return {
        "title": html_lib.unescape(title_match.group(1).strip()) if title_match else "",
        "text": html_to_text(proc.stdout),
    }


def read_page(url: str, cdp_url=None, chrome_bin=None, wait_s: int = DEFAULT_WAIT_S):
    """Read a rendered page: CDP first, ``--dump-dom`` fallback.

    Returns ``{"title": str, "text": str}`` or None when neither path
    works. The caller must treat None as "browser unavailable", never
    as evidence about the page.
    """
    page = cdp_read_page(cdp_url or DEFAULT_CDP_URL, url, wait_s=wait_s)
    if page is not None:
        return page
    return dump_dom_read_page(url, chrome_bin=chrome_bin, wait_s=wait_s)


__all__ = [
    "DEFAULT_CDP_URL",
    "WebSocketError",
    "cdp_read_page",
    "dump_dom_read_page",
    "html_to_text",
    "read_page",
]
