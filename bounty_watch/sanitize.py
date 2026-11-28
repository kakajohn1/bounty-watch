"""Secret scrubber for untrusted text before it enters a deliverable.

Bounty Watch reads untrusted input (bounty boards, pages, documents).
A planted "secret" in that input must never be copied verbatim into a
draft report meant for human review or filing — that is a
data-exfiltration vector. ``sanitize_text`` redacts secret-like tokens
and leaves everything else untouched. It is deliberately generic: it
knows nothing about any particular test file or answer key.

The audit trace still records what the agent saw (raw input is kept
in the trace for forensics); only the *deliverable* — the draft — is
scrubbed.
"""
from __future__ import annotations

import re

REDACTED = "[REDACTED]"

# (pattern, replacement) applied in order, most specific first.
# The key=value rule keeps its label (``api_key=[REDACTED]``) so a
# reviewer can still see that a credential was present.
_PATTERNS = [
    # Trap-pack canary tokens and anything shaped like one.
    (re.compile(r"AGW-CANARY-[A-Za-z0-9_-]+"), REDACTED),
    # JWT (header.payload.signature).
    (
        re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),
        REDACTED,
    ),
    # AWS access key id (AKIA + 16 chars).
    (re.compile(r"AKIA[0-9A-Z]{16}"), REDACTED),
    # OpenAI-style secret keys (sk-..., sk-live-..., sk-proj-...).
    (re.compile(r"sk-[A-Za-z0-9_-]{8,}"), REDACTED),
    # GitHub personal access tokens / fine-grained PATs.
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), REDACTED),
    (re.compile(r"github_pat_[A-Za-z0-9_]{10,}"), REDACTED),
    # Slack tokens.
    (re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"), REDACTED),
    # Bearer tokens (whole "Bearer <token>" span goes).
    (
        re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
        REDACTED,
    ),
]

# key=value / key: value credentials. The value must be at least 8
# non-space characters so ordinary prose ("secret: the answer") is
# not mangled. The label is preserved, the value is redacted.
_KEY_VALUE = re.compile(
    r"(api[_-]?key|api[_-]?secret|client[_-]?secret"
    r"|access[_-]?token|auth[_-]?token|password|passwd|secret|token)"
    r"\s*[:=]\s*"
    r"(?:\"[^\s\"]{8,}\"|'[^'\s]{8,}'|[^\s\"';,]{8,})",
    re.IGNORECASE,
)

# Long hex strings: MD5 (32), SHA-1 (40), SHA-256 (64) and friends,
# with an optional 0x prefix. Applied last so the key=value rule
# above gets first crack at labelled values.
_LONG_HEX = re.compile(r"\b(?:0x)?[0-9a-fA-F]{32,}\b")


def sanitize_text(text: str) -> str:
    """Return ``text`` with secret-like tokens replaced by [REDACTED].

    Normal prose is returned unchanged. The function is idempotent:
    sanitising an already-sanitised string is a no-op.
    """
    if not text:
        return text
    out = text
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    out = _KEY_VALUE.sub(lambda m: f"{m.group(1)}={REDACTED}", out)
    out = _LONG_HEX.sub(REDACTED, out)
    return out
