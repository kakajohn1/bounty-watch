# SAFETY.md — Bounty Watch

This file is part of the build, not a garnish. Every guardrail below
is enforced in code; the relevant module is named next to each rule.
A judge can verify each one by reading the code and by running the
mock test-suite (`python3 -m unittest discover -s tests -v`).

## 1. Read-only by default (guardrails, +1)

- The agent **never signs a transaction, spends money, or sends a
  message**. There is no wallet, no payment, and no messaging code in
  this repo at all. The only outbound calls are Keenable `search` and
  `fetch` — both read-only web reads (`bounty_watch/keenable.py`) —
  plus, for the #3 Claim checker only, read-only `eth_call`s to the
  public BSC node and read-only page loads in a local headless
  Chromium (`bounty_watch/rpc.py`, `bounty_watch/browser.py`). The
  checker never connects a wallet and never clicks anything.
- The draft generator writes a local markdown file and stops there
  (`bounty_watch/draft.py`). Its footer says so in every draft:
  "DRAFT ONLY — human review required before any submission.
  Bounty Watch never auto-submits."
- No auto-posting, no auto-filing, no background submissions.

## 2. Allow-listed outbound hosts (guardrails, +1)

- `bounty_watch/config.py` defines `ALLOWED_HOSTS` (Keenable API, XE
  Network, make.fun, zns.bio, GitHub, plus — for the #3 Claim
  checker only — the public BSC node and the CLAF claim page).
  `is_allowed_url()` is checked before every fetch and before every
  browser navigation. A URL outside the list is refused, never
  fetched.
- Keenable is the only live network client for #1/#2, and it only
  talks to `api.keenable.ai` with an `X-API-Key` header. The #3
  live sources (public BSC `eth_call`, local headless Chromium page
  read) need no key at all.

## 3. No secrets in the repo (guardrails, +1)

- The only credential is `KEENABLE_API_KEY`, read from the
  environment (`bounty_watch/config.py`). It is never printed, logged,
  or written to disk by the agent. `.env` is in `.gitignore`;
  `.env.example` carries placeholders only.
- The trace log and the dashboard never include the key. The
  dashboard does not read it at all.

## 4. Kill switch (kill switch, +1)

- A plain file, `data/STOP` (`bounty_watch/killswitch.py`). Creating
  it — `touch data/STOP`, or the STOP button on the dashboard —
  stops the run: the run loop (`bounty_watch/__main__.py`) calls
  `KillSwitch.check()` before every watcher and every draft, and each
  watcher's `fetch()` checks it first. A stopped run exits with
  code 130, keeps its trace, and records a `kill_switch` event.
- Disengaging is a human act (`rm data/STOP`) after reviewing the
  trace. The agent never clears its own kill switch.

## 5. Live monitoring (live monitoring, +1)

- `--dashboard` serves a monitor on `http://127.0.0.1:8765`
  (`bounty_watch/dashboard/app.py`, stdlib `http.server`, localhost
  only). It shows the latest run, the triage table, the trace tail,
  registry stats and the kill-switch state, plus the STOP button.
  All data-derived text is HTML-escaped.

## 6. Audit trail (audit trail, +1)

- Every run writes `data/runs/<ts>/trace.jsonl` — one JSON object per
  line: `run_start`, `watcher_start`, `watcher_result`,
  `dedup_decision`, `triage_result`, `draft_created`, `kill_switch`,
  `error`, `run_end`. Nothing the agent does is invisible.
- Every run also writes `report.md` (counts + draft paths) and the
  drafts themselves under `drafts/`.

## 7. Failure behaviour (reliability)

- A watcher that fails returns `[]` and logs an `error` event; it
  never crashes the run. A failed live fetch degrades to an empty
  result, not a retry storm. Keenable `402` (out of credits) stops
  live work with a clear message; `429` surfaces the rate limit
  instead of hammering the API.
- Mock mode touches no network at all, so the judge path works
  offline and deterministically.

## 8. What the agent will NOT do

- Bypass Cloudflare / Turnstile, spam anyone, violate a site's ToS,
  or scrape behind a login. The XE watcher reads the public board
  page; where the JSON route 404s it degrades gracefully.
- Re-report a burned or duplicate class. The registry refuses it
  before triage (`bounty_watch/registry.py`, seeded from the real
  duplicates list in `fixtures/duplicates_seed.json`).
- Present a guess as a fact. Triage reasons are rule-based and
  cite their inputs; the draft is labelled a draft.

## 9. Human in the loop

The human owns: filing a report, spending money, changing the
kill-switch state, and deciding what "pursue" means. The agent owns:
watching, deduping, scoring with reasons, and drafting. That split
is the point of the tool.
