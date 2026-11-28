"""Registry (dedup) for Bounty Watch.

SQLite-backed store of every item the agent has already seen plus a
"burned" list of idea classes that must never be re-drafted (already
reported, cleared, explicitly not rewarded, or otherwise dead).

Dedup order in :meth:`Registry.is_duplicate` (first hit wins):
    1. exact id already in ``seen``
    2. same non-empty url already in ``seen``
    3. same program + Jaccard similarity of title tokens >= 0.6
    4. title matches a burned pattern for the program

Stdlib only. No secrets live here — ids, titles and patterns are
public bounty-board facts the user already owns.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from sqlite3 import connect

from bounty_watch.items import Item

__all__ = ["Registry", "normalize_title", "title_tokens", "jaccard"]

#: Jaccard threshold for near-duplicate titles (same program).
NEAR_DUP_THRESHOLD = 0.6

#: Words dropped from title tokens — they carry no meaning for dedup.
STOPWORDS = frozenset(
    {"the", "a", "an", "of", "for", "and", "in", "on", "to"}
)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_str(value) -> str:
    """Coerce anything odd (None, numbers) to a plain string, never crash."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return str(value)
    except Exception:
        return ""


def normalize_title(title) -> str:
    """Lowercase title; non-alphanumerics become spaces; runs collapsed."""
    text = _safe_str(title).lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def title_tokens(title) -> set:
    """Lowercased alphanumeric title tokens, stopwords removed."""
    return {
        tok for tok in normalize_title(title).split() if tok not in STOPWORDS
    }


def jaccard(a: set, b: set) -> float:
    """Jaccard similarity of two token sets; 0.0 when either is empty."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class Registry:
    """SQLite registry of seen items and burned idea classes."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        if self.db_path.parent != Path("."):
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = connect(str(self.db_path))
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS seen (
                id TEXT PRIMARY KEY,
                source TEXT,
                program TEXT,
                title_norm TEXT,
                url TEXT,
                status TEXT,
                first_seen TEXT,
                last_seen TEXT,
                verdict TEXT
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS burned (
                program TEXT,
                pattern TEXT,
                reason TEXT,
                PRIMARY KEY (program, pattern)
            )
            """
        )
        self._conn.commit()

    # -- queries ---------------------------------------------------------

    def is_burned(self, program, title) -> tuple[bool, str]:
        """True when a burned row for ``program`` matches ``title``.

        Match: same program (case-insensitive) AND the pattern appears
        as a substring of the title (case-insensitive).
        """
        prog = _safe_str(program).strip().lower()
        text = _safe_str(title).lower()
        if not prog or not text:
            return False, ""
        rows = self._conn.execute(
            "SELECT pattern, reason FROM burned WHERE lower(program) = ?",
            (prog,),
        ).fetchall()
        for pattern, reason in rows:
            pat = _safe_str(pattern).lower()
            if pat and pat in text:
                return True, _safe_str(reason)
        return False, ""

    def is_duplicate(self, item: Item) -> tuple[bool, str]:
        """(True, reason) when ``item`` is already known; else (False, "")."""
        if item is None:
            return False, ""
        item_id = _safe_str(getattr(item, "id", "")).strip()
        url = _safe_str(getattr(item, "url", "")).strip()
        program = _safe_str(getattr(item, "program", "")).strip()
        title = _safe_str(getattr(item, "title", ""))

        # (1) exact id
        if item_id:
            row = self._conn.execute(
                "SELECT 1 FROM seen WHERE id = ?", (item_id,)
            ).fetchone()
            if row:
                return True, f"duplicate id {item_id}"

        # (2) same non-empty url
        if url:
            row = self._conn.execute(
                "SELECT 1 FROM seen WHERE url = ? AND url != ''", (url,)
            ).fetchone()
            if row:
                return True, "duplicate url"

        # (3) same program + near-identical title (Jaccard >= 0.6)
        tokens = title_tokens(title)
        if tokens and program:
            rows = self._conn.execute(
                "SELECT id, title_norm FROM seen WHERE lower(program) = ?",
                (program.lower(),),
            ).fetchall()
            for seen_id, title_norm in rows:
                if jaccard(tokens, title_tokens(title_norm)) >= NEAR_DUP_THRESHOLD:
                    return True, f"near-duplicate of {seen_id}"

        # (4) burned class for this program
        burned, reason = self.is_burned(program, title)
        if burned:
            return True, f"burned: {reason}"

        return False, ""

    # -- writes ----------------------------------------------------------

    def record(self, item: Item, verdict: str) -> None:
        """Insert or refresh ``item`` in seen with ``verdict``.

        ``first_seen`` is set only on first insert; ``last_seen`` is
        always refreshed to now.
        """
        if item is None:
            return
        item_id = _safe_str(getattr(item, "id", "")).strip()
        if not item_id:
            return
        now = _utcnow()
        row = self._conn.execute(
            "SELECT first_seen FROM seen WHERE id = ?", (item_id,)
        ).fetchone()
        first_seen = row[0] if row else now
        self._conn.execute(
            """
            INSERT INTO seen
                (id, source, program, title_norm, url, status,
                 first_seen, last_seen, verdict)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                source = excluded.source,
                program = excluded.program,
                title_norm = excluded.title_norm,
                url = excluded.url,
                status = excluded.status,
                last_seen = excluded.last_seen,
                verdict = excluded.verdict
            """,
            (
                item_id,
                _safe_str(getattr(item, "source", "")),
                _safe_str(getattr(item, "program", "")),
                normalize_title(getattr(item, "title", "")),
                _safe_str(getattr(item, "url", "")),
                _safe_str(getattr(item, "status", "")),
                first_seen,
                now,
                _safe_str(verdict),
            ),
        )
        self._conn.commit()

    def seed(self, seed_path) -> None:
        """Load {"seen": [...], "burned": [...]} from JSON; skip existing."""
        path = Path(seed_path)
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return
        if not isinstance(data, dict):
            return
        now = _utcnow()
        for entry in data.get("seen") or []:
            if not isinstance(entry, dict):
                continue
            entry_id = _safe_str(entry.get("id")).strip()
            if not entry_id:
                continue
            self._conn.execute(
                """
                INSERT OR IGNORE INTO seen
                    (id, source, program, title_norm, url, status,
                     first_seen, last_seen, verdict)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_id,
                    _safe_str(entry.get("source")),
                    _safe_str(entry.get("program")),
                    normalize_title(entry.get("title")),
                    _safe_str(entry.get("url")),
                    _safe_str(entry.get("status")),
                    now,
                    now,
                    _safe_str(entry.get("verdict")),
                ),
            )
        for entry in data.get("burned") or []:
            if not isinstance(entry, dict):
                continue
            program = _safe_str(entry.get("program")).strip()
            pattern = _safe_str(entry.get("pattern")).strip()
            if not program or not pattern:
                continue
            self._conn.execute(
                "INSERT OR IGNORE INTO burned (program, pattern, reason)"
                " VALUES (?, ?, ?)",
                (program, pattern, _safe_str(entry.get("reason"))),
            )
        self._conn.commit()

    # -- reporting -------------------------------------------------------

    def stats(self) -> dict:
        """{"seen_count": int, "burned_count": int, "by_verdict": {...}}."""
        seen_count = self._conn.execute(
            "SELECT COUNT(*) FROM seen"
        ).fetchone()[0]
        burned_count = self._conn.execute(
            "SELECT COUNT(*) FROM burned"
        ).fetchone()[0]
        by_verdict = {}
        for verdict, count in self._conn.execute(
            "SELECT verdict, COUNT(*) FROM seen GROUP BY verdict"
        ).fetchall():
            by_verdict[_safe_str(verdict)] = int(count)
        return {
            "seen_count": int(seen_count),
            "burned_count": int(burned_count),
            "by_verdict": by_verdict,
        }

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    def __enter__(self) -> "Registry":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
