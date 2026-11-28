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
bounty-watch: mode=mock seen=9 new=5 dup=4 pursue=2 watch=3 skip=4 drafts=5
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
  watchers/        xe.py, makefun.py, freemint.py (+ base.py)
  dashboard/       stdlib http.server live monitor (app.py)
fixtures/          mock boards + the duplicates seed (real cases)
tests/             unittest, stdlib only
```

## Safety

Read `SAFETY.md`. Short version: read-only by default, allow-listed
outbound hosts, no secrets in the repo, kill switch enforced in code,
full audit trail on every run, no auto-submission ever.

## License

MIT — see `LICENSE`.
