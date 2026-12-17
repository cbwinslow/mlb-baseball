## 1. Rehearse on an empty database

- [x] 1.1 Create a disposable database `mlb_fresh_rehearsal` (name it in the log; never `mlb`). Run `mlb preflight --with-conform`, `mlb migrate`, and record the result. Verify: every migration applies from empty; failures listed with their step.
  - 2026-11-08: `mlb_fresh_rehearsal_20261108` (dated, because the older `mlb_fresh_rehearsal` holds a partial copy). `preflight --with-conform` OK; `migrate` applied every migration file in `migrations/` from empty (0001–0116) in 84s with no failures.
- [ ] 1.2 Run `mlb bootstrap` for a two-season slice (or the closest the commands allow; record how a slice is selected). Verify: per-source outcome, rows, request count and time recorded in `design.md`.
- [ ] 1.3 Run `mlb coverage`, `mlb conform`, `mlb audit`, `mlb doctor`. Verify: every FAIL and every gap listed with the command that closes it.

- [x] 1.0 Finding: `bootstrap` had no way to take a slice (statcast from 2008, MLB API history takes days, etc.). Added `--since-year` / `MLB_BOOTSTRAP_SINCE_YEAR` / `bootstrap_since_year` (config + `mlb bootstrap` + `mlb ingest`), applied to the season loops of statcast, statcast_leaderboard, bref, fangraphs, retrosheet, retrosheet_gamelog, mlb_api and the era archives of retrosheet_event / retrosheet_box. Sources with no season grain (register, lahman, reference tables, the market catalogs) load whole. Tests: config, CLI dispatch, statcast, retrosheet_event.

## 2. Fix what the rehearsal finds

- [ ] 2.1 For each failure or hidden manual step, fix it at its originating layer with a test that starts from an empty schema. Verify: one task line added per finding; each closes with a passing test.
  - **Finding (2026-11-08): a second database on the same machine bootstraps empty, silently.** `downloads/<source>/manifest.json` records `status: "loaded"` per archive with no database identity. On `mlb_fresh_rehearsal_20261108`, `retrosheet_event` and `retrosheet_box` both reported `success` with **0 rows in under a second** while every archive was already marked `loaded` by the production database. A fresh clone (no manifest) is unaffected; a rebuild-after-restore or any second database gets empty raw tables and a successful run record. Needs a decision: record the target database in the manifest entry (reuse the downloaded file, re-parse when the database differs) or move load-state into `meta` where it is naturally per-database.
- [ ] 2.2 Decide and record how the price backfills and `raw.mlb_person` roster gap join the new-user path (new ADR if the decision is hard to reverse).

## 3. One command for a new user

- [ ] 3.1 Add the chaining command (resumable, safe to re-run, stops on a failed hard step with the step name and fix). Verify: dispatch-level test through the real argument parser; run-twice test on the fixture slice.
- [ ] 3.2 Add the automated fixture-slice proof to the test suite. Verify: passes on a disposable PostgreSQL.

## 4. Close out

- [ ] 4.1 Update `docs/BOOTSTRAP_RUNBOOK.md` (single command, time and disk estimates from the ledger, skipped-source reasons).
- [ ] 4.2 Changelog entry in `changelog/`; `mlb doctor` clean on the rehearsal database.
