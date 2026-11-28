"""Keenable client (read-only web search + fetch).

Thin stdlib-only wrapper around https://api.keenable.ai/v1/*.

Cost: one search or one fetch = $0.004 (1 credit). Billing is free.
The API key is passed in at construction (from ``KEENABLE_API_KEY`` via
``load_config``) and is NEVER logged or printed anywhere in this module.

Error mapping (per Keenable docs):
    401 -> invalid_api_key (key rejected; do not retry with the same key)
    402 -> insufficient_credits (stop; do not retry)
    429 -> rate_limited (back off; the caller decides whether to retry)
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .config import is_allowed_url

BASE_URL = "https://api.keenable.ai/v1"
_TIMEOUT_S = 30


class KeenableError(Exception):
    """Raised for any Keenable API failure. Never carries the API key."""


class KeenableClient:
    """Read-only client for Keenable search / fetch / billing."""

    def __init__(self, api_key: str | None):
        if not api_key:
            raise KeenableError("missing_api_key: KeenableClient needs an API key")
        self._api_key = api_key

    # -- public API ----------------------------------------------------

    def search(self, query: str, max_results: int = 5, site: str | None = None) -> list[dict]:
        """Search the web. Returns a list of result dicts with keys
        ``title``, ``url``, ``description``, ``snippet``, ``published_at``.
        """
        body: dict = {"query": query}
        if site:
            body["site"] = site
        if max_results is not None:
            body["max_results"] = max_results
        payload = self._post("/search", body)
        results = payload.get("results") or payload.get("data") or []
        out = []
        for r in results if isinstance(results, list) else []:
            if not isinstance(r, dict):
                continue
            out.append(
                {
                    "title": r.get("title") or "",
                    "url": r.get("url") or "",
                    "description": r.get("description") or "",
                    "snippet": r.get("snippet") or r.get("description") or "",
                    "published_at": r.get("published_at"),
                }
            )
        return out[:max_results] if max_results else out

    def fetch(self, url: str) -> dict:
        """Fetch one page as clean markdown. Returns a dict with keys
        ``url``, ``title``, ``content``, ``description``.

        Refuses any URL outside the allow-list BEFORE any request is made.
        """
        if not is_allowed_url(url):
            raise KeenableError(f"url_not_allowed: {url}")
        payload = self._post("/fetch", {"urls": [url]})
        results = payload.get("results") or payload.get("data") or []
        if isinstance(results, list) and results and isinstance(results[0], dict):
            r = results[0]
            return {
                "url": r.get("url") or url,
                "title": r.get("title") or "",
                "content": r.get("content") or "",
                "description": r.get("description") or "",
            }
        return {"url": url, "title": "", "content": "", "description": ""}

    def billing(self) -> dict:
        """Read the account price list (free, read-only)."""
        return self._get("/billing")

    # -- internals -----------------------------------------------------

    def _headers(self) -> dict:
        return {
            "X-API-Key": self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            BASE_URL + path, data=data, headers=self._headers(), method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            raise self._map_http_error(e) from None
        except urllib.error.URLError as e:
            raise KeenableError(f"network_error: {e.reason}") from None
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            raise KeenableError("bad_response: Keenable returned non-JSON")
        return parsed if isinstance(parsed, dict) else {"data": parsed}

    def _post(self, path: str, body: dict) -> dict:
        return self._request("POST", path, body)

    def _get(self, path: str) -> dict:
        return self._request("GET", path)

    @staticmethod
    def _map_http_error(e: urllib.error.HTTPError) -> KeenableError:
        try:
            detail = e.read().decode("utf-8", errors="replace")
        except Exception:
            detail = ""
        try:
            msg = json.loads(detail).get("message") or json.loads(detail).get("error") or ""
        except Exception:
            msg = detail.strip()[:200]
        if e.code == 401:
            return KeenableError(f"invalid_api_key: {msg or 'Malformed API key'}")
        if e.code == 402:
            return KeenableError(
                "insufficient_credits — stop, do not retry: "
                f"{msg or 'account out of credits'}"
            )
        if e.code == 429:
            retry_after = e.headers.get("Retry-After") if e.headers else None
            hint = f" (Retry-After: {retry_after}s)" if retry_after else ""
            return KeenableError(f"rate_limited: {msg or 'too many requests'}{hint}")
        return KeenableError(f"http_{e.code}: {msg or 'Keenable request failed'}")
