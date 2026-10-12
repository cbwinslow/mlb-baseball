# 2026-10-12 — less nightly/5-minute load (code only; nothing deployed or run on production)

Change: `openspec/changes/stabilize-and-market-store` tasks 1.4, 1.5, 1.6 (code and unit tests; no production data touched).

- Retrosheet event refresh (1.5): a forced refresh whose archive bytes and parser version match the last load skips parse/load (`tests/unit/test_retrosheet_event_skip.py`).
- `mlb_api` update (1.6): roster, transactions and draft are checked at most hourly and written only when the fetched rows changed. The 5-minute tick no longer rewrites ~60k transaction rows. Live games and today's schedule are untouched. Not yet measured: WAL drop over 3 days.
- Coverage/repair (1.4): `mlb nightly` runs `coverage` and `repair --dry-run` on Mondays only. `mlb coverage` uses a row estimate and no date range for the two 150 GB market tables. Not yet measured: `pg_stat_statements` run showing no `count(*)` on them.
- Unit suite: 1153 passed, 4 skipped. DB-backed integration tests were not run locally; CI runs them.
