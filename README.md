# Bounty Watch

A read-only agent that watches bounty boards, competitions and free-mint
pages, removes duplicates, triages what is new, and drafts the report —
so a human only reviews and files.

Built for **Agentware 2026**, track **Research & Study**. Solo entry.
Prizes it is aiming at: 1st place ($800) and the safety bonus (+4).

## What it does (one run)

1. **Watch** — XE Network board, make.fun competitions, free-mint /
   airdrop pages (mock fixtures by default; Keenable live sources with
   `--live`).
2. **Dedup** — a SQLite registry of everything already seen plus a
   "burned" list of finding classes that are duplicates or not rewarded.
   A re-report of a burned class is refused before any work is spent.
3. **Triage** — deterministic, explainable scoring (0–100) with reasons:
   severity, reward signal, freshness, program status. Verdicts:
   `pursue` (≥60), `watch` (30–59), `skip` (<30 or duplicate/burned).
4. **Draft** — a paste-ready markdown report per pursue/watch item.
   The agent **never submits anything**; a human reviews and files.
5. **Trace** — every run writes `data/runs/<ts>/trace.jsonl`
   (what it saw, decided, called, got back) and `report.md`.
6. **Monitor** — `python3 -m bounty_watch --mock --dashboard` serves a
   live monitor at http://127.0.0.1:8765 with a kill switch.

## Run it (judge path, under 15 minutes, no key, no install)

```bash
git clone https://github.com/kakajohn1/bounty-watch.git
cd bounty-watch
python3 -m bounty_watch --mock
```

Python 3.12+, standard library only — nothing to install. Mock mode
touches no network and needs no credentials. Output:

```
bounty-watch: mode=mock seen=12 new=8 dup=4 pursue=1 watch=6 skip=5 drafts=7
bounty-watch: report data/runs/<ts>/report.md
bounty-watch: trace data/runs/<ts>/trace.jsonl
```

Run the tests:

```bash
python3 -m unittest discover -s tests -v
```

## Live mode

```bash
cp .env.example .env        # then put your key in .env (never commit it)
export KEENABLE_API_KEY=... # or set it in .env
python3 -m bounty_watch --live
```

Live mode reads the web through Keenable (search/fetch, $0.004/call).
It is still read-only: no transaction is ever signed, no money is ever
spent, no message is ever sent. The XE board's JSON route 404s, so the
live XE watcher fetches the board page and extracts entries
best-effort — and falls back to an empty result (never a crash) when
the page cannot be read.

## #2 — Clipper (Open Track, stretch adapter)

The same core (watch → dedup → triage → draft → trace → kill
switch) with a different watcher: instead of bounty boards it watches
source videos (streams / podcasts) for clip-worthy moments and drafts
a **clip brief** — title, timestamps, hook, hashtags, vertical format
— for a human editor. It never edits video and never posts anything.

```bash
python3 -m bounty_watch --mock --clipper
```

Mock mode reads `fixtures/mock_clipper.json` (6 moments from a GTA 6
stream and a podcast, including one near-duplicate re-listing and one
planted token that the brief redacts). Output:

```
bounty-watch: mode=mock seen=6 new=5 dup=1 pursue=2 watch=2 skip=2 drafts=4
bounty-watch: report data/runs/<ts>/report.md
bounty-watch: trace data/runs/<ts>/trace.jsonl
```

Clip strength maps to the shared triage's severity (high/medium/low)
and the engagement signal to its reward field, so the same rule-based
scoring ranks moments: strong moment + engagement + fresh + open =
`pursue` (≥60). A second run finds all 6 as duplicates, 0 new drafts.

#1 Bounty Watch (Track C, submitted 28 Nov 2026) is frozen — the
default run is unchanged; `--clipper` only swaps the watcher set and
the brief format.

## #3 — Claim checker (Browser Agent, stretch adapter)

The same core with a different watcher: instead of bounty boards it
checks claim targets — a contract + a claim page + a wallet — and
drafts a **claim report**: window open/closed, claimable amount, what
the page says, what the chain says, and the one action a human must
take. It **never claims, never signs, never spends**.

```bash
python3 -m bounty_watch --mock --claim
```

Mock mode reads `fixtures/mock_claims.json` (4 canned claim states:
CLAF open with 16,666.6 $CLAF claimable, CLAF closed as on 24 Nov
2026, Ptah IAO not open yet, and an open window with nothing
claimable). Output:

```
bounty-watch: mode=mock seen=4 new=4 dup=0 pursue=1 watch=1 skip=2 drafts=2
bounty-watch: report data/runs/<ts>/report.md
bounty-watch: trace data/runs/<ts>/trace.jsonl
```

Claim state maps to the shared triage's severity (open + claimable
→ High, open + nothing → Medium, closed → Low) and the claimable
amount to its reward field, so the same rule-based scoring ranks
claims: open + claimable + fresh + open = `pursue` (65). A state
change (closed → open) is a new item — the item URL carries a
`#state=<state>` fragment, the same trick the clipper uses with
`?t=<start>s` — while a re-check of the same state dedups. A second
run finds all 4 as duplicates, 0 new drafts.

Live mode needs **no Keenable key** — it checks each target two
independent, read-only ways:

```bash
python3 -m bounty_watch --live --claim
```

1. **On-chain** (public BSC node, `eth_call` only): presale
   `isOpen()`, `claimable(wallet)`, `balanceOf(wallet)`. This is
   authoritative for the numbers.
2. **In-browser** (local headless Chromium via CDP, `--dump-dom`
   fallback): opens the claim page and reads what it says
   ("Not open yet" vs an open window). The browser only navigates
   and reads — it never logs in, never connects a wallet, never
   clicks. It needs a headless Chrome on the machine (see
   `bounty_watch/browser.py`); when no browser is available the run
   degrades to the on-chain check and says so in the trace.

Solari's managed browser does **not** work from this VM (its
WebSocket is blocked by the VM proxy), so the checker deliberately
does not depend on it.

#1 Bounty Watch (Track C, submitted 28 Nov 2026) and #2 Clipper are
frozen — the default and `--clipper` runs are unchanged; `--claim`
only swaps the watcher set and the report format.

## Kill switch

One action stops everything, mid-run:

```bash
touch data/STOP            # or press STOP on the dashboard
python3 -m bounty_watch --mock   # exits 130, trace records the stop
rm data/STOP               # human disengages after reviewing the trace
```

The run loop checks the switch before every watcher and every draft.

## Layout

```
bounty_watch/
  __main__.py      run loop: watch -> dedup -> triage -> draft -> report
  config.py        env config + outbound host allow-list
  items.py         Item / TriageResult shapes
  trace.py         JSONL audit trail
  killswitch.py    STOP-file kill switch
  registry.py      SQLite dedup + burned-class registry
  keenable.py      Keenable search/fetch client (live mode)
  triage.py        rule-based scoring with reasons
  draft.py         markdown report generator (never auto-submits)
  clip_brief.py    clip-brief renderer for the #2 Clipper adapter
  claim_report.py  claim-report renderer for the #3 Claim checker
  rpc.py           read-only BSC eth_call client for the #3 checker
  browser.py       local headless Chromium page reader (CDP +
                   --dump-dom fallback) for the #3 checker
  watchers/        xe.py, makefun.py, freemint.py, clipper.py,
                   claim.py (+ base.py)
  dashboard/       stdlib http.server live monitor (app.py)
fixtures/          mock boards + the duplicates seed (real cases)
                   + mock_clipper.json (6 clip moments, openly mock URLs)
                   + mock_claims.json (4 canned claim states)
tests/             unittest, stdlib only
                   + test_clipper.py (watcher, triage mapping, briefs, e2e)
                   + test_claim.py (watcher, triage mapping, reports,
                     RPC + CDP helpers, e2e)
```

## Safety

Read `SAFETY.md`. Short version: read-only by default, allow-listed
outbound hosts, no secrets in the repo, kill switch enforced in code,
full audit trail on every run, no auto-submission ever.

## License

MIT — see `LICENSE`.
