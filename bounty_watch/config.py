"""Configuration for Bounty Watch.

All secrets come from the environment — never from code or a checked-in
file. The only credential the agent ever needs is ``KEENABLE_API_KEY``
(live mode). Mock mode needs nothing at all.

Environment variables:
    BOUNTY_WATCH_MODE        "mock" (default) or "live"
    KEENABLE_API_KEY         Keenable API key (live mode only)
    BOUNTY_WATCH_DATA_DIR    where runs, registry and STOP live (default: ./data)
    BOUNTY_WATCH_DASH_PORT   dashboard port (default 8765)
    BOUNTY_WATCH_MAX_ITEMS   max items taken per source per run (default 20)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


# Hosts the agent is ever allowed to contact. Anything else is refused
# by the Keenable client and by the watchers before any request is made.
ALLOWED_HOSTS = (
    "api.keenable.ai",
    "xe.network",
    "www.xe.network",
    "bounty.xe.network",
    "make.fun",
    "www.make.fun",
    "api.make.fun",
    "zns.bio",
    "www.zns.bio",
    "github.com",
    "api.github.com",
    # #3 Claim checker (read-only): the public BSC node for eth_call
    # and the CLAF claim page for the in-browser status read.
    "bsc-dataseed1.binance.org",
    "claim.claf.markets",
)


def is_allowed_url(url: str) -> bool:
    """True only when the URL's host is on the allow-list (exact match)."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host in ALLOWED_HOSTS


@dataclass
class Config:
    mode: str = "mock"  # "mock" | "live"
    keenable_api_key: str | None = None
    data_dir: Path = Path("data")
    dash_port: int = 8765
    max_items_per_source: int = 20

    @property
    def run_dir(self) -> Path:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return self.data_dir / "runs" / ts

    @property
    def kill_file(self) -> Path:
        return self.data_dir / "STOP"

    @property
    def registry_path(self) -> Path:
        return self.data_dir / "registry.db"


def load_config(env: dict | None = None, needs_keenable: bool = True) -> Config:
    """Build a Config from the environment. Never logs the API key.

    ``needs_keenable`` is False for adapters whose live sources do
    not use Keenable at all (the #3 Claim checker reads a public RPC
    and a public page) — those live runs must not demand a key they
    will never use. The default (True) keeps the frozen #1/#2 live
    behaviour: live mode without a key is refused up front.
    """
    e = os.environ if env is None else env
    mode = (e.get("BOUNTY_WATCH_MODE") or "mock").strip().lower()
    if mode not in ("mock", "live"):
        raise ValueError('BOUNTY_WATCH_MODE must be "mock" or "live"')
    key = e.get("KEENABLE_API_KEY") or None
    if mode == "live" and needs_keenable and not key:
        raise ValueError(
            "live mode needs KEENABLE_API_KEY (or run with --mock). "
            "Get a key at https://app.keenable.ai/console/api-keys"
        )
    data_dir = Path(e.get("BOUNTY_WATCH_DATA_DIR") or "data")
    try:
        port = int(e.get("BOUNTY_WATCH_DASH_PORT") or 8765)
    except ValueError:
        port = 8765
    try:
        max_items = int(e.get("BOUNTY_WATCH_MAX_ITEMS") or 20)
    except ValueError:
        max_items = 20
    return Config(
        mode=mode,
        keenable_api_key=key,
        data_dir=data_dir,
        dash_port=port,
        max_items_per_source=max_items,
    )
