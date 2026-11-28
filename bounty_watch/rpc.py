"""Read-only BSC JSON-RPC client for the Claim checker (#3 Browser Agent).

Stdlib only (``urllib``). It makes ``eth_call``s — a read against a
public node — and nothing else: no transaction is ever built, signed
or sent, no wallet is ever connected. Every call is independent and
returns ``None`` on any failure (network error, RPC error, revert,
empty return) instead of raising, so one dead contract never kills a
run; the watcher records the gap in the trace and moves on.

Function selectors (computed from the signatures with ``cast sig``):
    isOpen()              0x47535d7b
    claimable(address)    0x402914f5
    balanceOf(address)    0x70a08231
    decimals()            0x313ce567

The default node is the public BSC seed used by the rest of the
project (``https://bsc-dataseed1.binance.org/``). The host is on the
allow-list in ``config.py``; ``eth_call`` refuses any other host.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from bounty_watch.config import is_allowed_url

DEFAULT_RPC_URL = "https://bsc-dataseed1.binance.org/"

SEL_IS_OPEN = "0x47535d7b"      # isOpen()
SEL_CLAIMABLE = "0x402914f5"    # claimable(address)
SEL_BALANCE_OF = "0x70a08231"   # balanceOf(address)
SEL_DECIMALS = "0x313ce567"     # decimals()

_ZERO_ADDRESS = "0x" + "0" * 40


def _is_address(value) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 42
        and value.startswith("0x")
        and all(c in "0123456789abcdefABCDEF" for c in value[2:])
    )


def _pad_address(address: str) -> str:
    """address -> 32-byte ABI word (24 zero bytes + 20 address bytes)."""
    return "000000000000000000000000" + address[2:].lower()


def eth_call_uint(rpc_url: str, to: str, data: str, timeout: int = 20):
    """``eth_call`` and decode the 32-byte uint256 result.

    Returns the int, or ``None`` when anything goes wrong: bad URL,
    host off the allow-list, network/RPC error, empty or malformed
    return data. A call to a contract that has no such function
    returns empty data, which also becomes ``None`` — never a guess.
    """
    if not _is_address(to) or not isinstance(data, str) or not data.startswith("0x"):
        return None
    if not is_allowed_url(rpc_url or ""):
        return None
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "eth_call",
            "params": [{"to": to, "data": data}, "latest"],
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        rpc_url, data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None
    if not isinstance(payload, dict) or "error" in payload:
        return None
    result = payload.get("result")
    if not isinstance(result, str) or not result.startswith("0x"):
        return None
    hexpart = result[2:]
    if not hexpart or len(hexpart) > 64 or any(
        c not in "0123456789abcdefABCDEF" for c in hexpart
    ):
        return None
    try:
        return int(hexpart, 16)
    except ValueError:
        return None


def check_target_rpc(rpc_url: str, target: dict) -> dict:
    """Read every on-chain signal for one claim target.

    ``target`` keys: ``wallet`` (required), ``presale`` / ``nft`` /
    ``token`` (contract addresses, any may be None). Returns a dict
    with ``None`` for every signal that could not be read:

        is_open       True/False from presale isOpen(), None if no
                      presale or the call failed
        claimable     raw base units from presale claimable(wallet),
                      None if no presale or the call failed
        decimals      token decimals (default 18 when unreadable —
                      only used to format ``claimable`` for humans;
                      the raw value is always kept alongside)
        nft_balance   balanceOf(wallet) on the NFT contract, None if
                      no NFT contract or the call failed
        token_balance balanceOf(wallet) on the token contract, None
                      if no token contract or the call failed
        checked       True when at least one call returned a value
    """
    wallet = target.get("wallet") or ""
    presale = target.get("presale")
    nft = target.get("nft")
    token = target.get("token")
    out = {
        "is_open": None,
        "claimable": None,
        "decimals": 18,
        "nft_balance": None,
        "token_balance": None,
        "checked": False,
    }
    if not _is_address(wallet):
        return out
    if _is_address(presale):
        opened = eth_call_uint(rpc_url, presale, SEL_IS_OPEN)
        if opened is not None:
            out["is_open"] = opened != 0
            out["checked"] = True
        claimed = eth_call_uint(
            rpc_url, presale, SEL_CLAIMABLE + _pad_address(wallet)
        )
        if claimed is not None:
            out["claimable"] = claimed
            out["checked"] = True
    if _is_address(nft):
        held = eth_call_uint(rpc_url, nft, SEL_BALANCE_OF + _pad_address(wallet))
        if held is not None:
            out["nft_balance"] = held
            out["checked"] = True
    if _is_address(token):
        held = eth_call_uint(rpc_url, token, SEL_BALANCE_OF + _pad_address(wallet))
        if held is not None:
            out["token_balance"] = held
            out["checked"] = True
        dec = eth_call_uint(rpc_url, token, SEL_DECIMALS)
        if dec is not None and 0 <= dec <= 36:
            out["decimals"] = dec
    return out


def format_units(raw, decimals: int = 18) -> str:
    """Base units -> human string (e.g. 16666600000000000000000 -> "16666.6").

    Returns "" for None / non-numeric input. Trailing zeros are
    trimmed, so 0 stays "0" and whole amounts print without a point.
    """
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return ""
    if value < 0:
        return ""
    try:
        places = int(decimals)
    except (TypeError, ValueError):
        places = 18
    places = max(0, min(36, places))
    # Plain split: whole part + fractional part, no float anywhere.
    text = str(value).rjust(places + 1, "0")
    whole = text[: len(text) - places] if places else text
    frac = text[len(text) - places :] if places else ""
    frac = frac.rstrip("0")
    return f"{whole}.{frac}" if frac else whole


__all__ = [
    "DEFAULT_RPC_URL",
    "check_target_rpc",
    "eth_call_uint",
    "format_units",
]
