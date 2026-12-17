"""`mlb doctor` — one command to check whether everything is actually working.
See CLAUDE.md "Operational health checks": every connector is expected to
contribute its own checks via health_check(), not be invisible until it
breaks.

Every check here is defensive against a database that's reachable but
otherwise not yet set up (no schemas, no migrations applied) — that's not a
hypothetical: it's exactly the state a brand-new clone's database is in
before the first `mlb migrate`, and doctor crashing with a raw traceback
right there is the worst possible first impression. Detail messages name the
actual next command to run (`mlb migrate`, `mlb ingest <source> --mode
bootstrap`) wherever there's an obvious one, not just "X is wrong" — the
point is to make doctor's output something a person (or an agent) can act on
directly, not just a status light.
"""

import psycopg

from mlb_baseball import (
    api,
    backup,
    catalog,
    conform,
    daemon,
    ingest,
    manifest,
    migrate,
    model,
    pipeline,
    report,
    visual,
)
from mlb_baseball.db import fetch_one, get_connection
from mlb_baseball.health import Check, check_never_vacuumed
from mlb_baseball.model import experiment, feature_select_stepwise
from mlb_baseball.registry import CONNECTORS

# Created by migrations/0116_postgres_extensions.sql when the server has them.
OPTIONAL_EXTENSIONS = (
    "fuzzystrmatch",
    "pg_similarity",
    "roaringbitmap",
    "pg_uuidv7",
    "pg_ivm",
    "plpgsql_check",
    "pgtap",
    "pg_partman",
    "pg_repack",
    "pg_buffercache",
    "timescaledb_toolkit",
    "jsonb_plpython3u",
    "hstore_plpython3u",
    "pg_duckdb",
    "hypopg",
    "pg_hint_plan",
    "orafce",
    "vectorscale",
    "pg_graphql",
    "pg_column_tetris",
    "multicorn",
    "pg_stat_kcache",
    "pg_qualstats",
    "pg_search",
)


def _database_reachable() -> Check:
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return Check("database reachable", True, "connected via DATABASE_URL")
    except Exception as exc:
        return Check(
            "database reachable",
            False,
            f"{exc} — check DATABASE_URL in .env points at a running Postgres instance",
        )


_REQUIRED_SCHEMAS = {"raw", "core", "gold", "meta"}


def _required_schemas_exist() -> Check:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname = ANY(%s)",
                (list(_REQUIRED_SCHEMAS),),
            )
            found = {row[0] for row in cur.fetchall()}
    missing = _REQUIRED_SCHEMAS - found
    if missing:
        return Check(
            "required schemas",
            False,
            f"missing: {', '.join(sorted(missing))} — run `mlb migrate`",
        )
    return Check("required schemas", True, f"{', '.join(sorted(_REQUIRED_SCHEMAS))} all present")


def _migrations_up_to_date() -> Check:
    with get_connection() as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SELECT version FROM public.schema_migrations")
            except psycopg.errors.UndefinedTable:
                conn.rollback()
                return Check("migrations", False, "no migrations applied yet — run `mlb migrate`")
            applied = {row[0] for row in cur.fetchall()}
    all_migrations = {p.name for p in migrate.MIGRATIONS_DIR.glob("*.sql")}
    pending = all_migrations - applied
    if pending:
        return Check(
            "migrations",
            False,
            f"pending: {', '.join(sorted(pending))} — run `mlb migrate`",
        )
    return Check("migrations", True, f"{len(applied)} applied, none pending")


def _downloads_directory_ok() -> Check:
    ok, detail = manifest.check_downloads_directory()
    return Check("downloads directory", ok, detail)


def _pg_stat_statements_enabled() -> Check:
    """Confirms pg_stat_statements is actually installed and tracking, not
    just present in pg_available_extensions — it requires being loaded via
    shared_preload_libraries (a server restart, not a plain CREATE
    EXTENSION), so a `CREATE EXTENSION IF NOT EXISTS` here could silently
    "succeed" while the extension still isn't actually recording anything.
    This is what makes real query-timing investigations possible at all
    (see docs/DECISIONS.md ADR-043) — flagging it here means a missing
    monitoring precondition shows up in `mlb doctor`, not only when someone
    goes looking for it mid-investigation."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'")
            if cur.fetchone() is None:
                return Check(
                    "pg_stat_statements",
                    False,
                    "not installed — run `CREATE EXTENSION pg_stat_statements` "
                    "(requires it in shared_preload_libraries first, server restart needed)",
                )
            cur.execute("SELECT count(*) FROM pg_stat_statements")
            (count,) = fetch_one(cur)
    return Check("pg_stat_statements", True, f"tracking {count} distinct statements")


def _analytics_extensions_enabled() -> Check:
    """Confirms migration 0099's contrib extensions are installed. These are
    plain `CREATE EXTENSION` (no shared_preload_libraries), so a green
    `migrations` check should imply this one -- a mismatch means the DB was
    migrated against an image without the contrib package."""
    required = ("pg_trgm", "unaccent", "btree_gist", "tablefunc")
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT extname, extversion FROM pg_extension WHERE extname = ANY(%s)",
                (list(required),),
            )
            installed: dict[str, str] = dict(cur.fetchall())
    missing = [ext for ext in required if ext not in installed]
    if missing:
        return Check(
            "analytics extensions",
            False,
            f"missing: {', '.join(missing)} -- run `mlb migrate` "
            "(the contrib package must be present in the Postgres image)",
        )
    detail = ", ".join(f"{ext} {installed[ext]}" for ext in required)
    return Check("analytics extensions", True, f"installed ({detail})")


def _optional_extensions() -> Check:
    """Reports which of migration 0116's optional extensions are installed.
    Informational: they are optional by design (ADR-302), so absence is never a
    failure -- but a package that is installed on the server yet not created in
    this database is, since that means 0116 ran before the install."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT a.name, e.extname IS NOT NULL FROM pg_available_extensions a "
                "LEFT JOIN pg_extension e ON e.extname = a.name WHERE a.name = ANY(%s)",
                (list(OPTIONAL_EXTENSIONS),),
            )
            state: dict[str, bool] = dict(cur.fetchall())
    pending = sorted(n for n, created in state.items() if not created)
    present = sorted(n for n, created in state.items() if created)
    absent = sorted(set(OPTIONAL_EXTENSIONS) - set(state))
    detail = f"{len(present)} installed"
    if absent:
        detail += f"; not on server: {', '.join(absent)}"
    if pending:
        return Check(
            "optional extensions",
            False,
            detail + f"; available but not created: {', '.join(pending)} -- "
            "run `psql -f migrations/0116_postgres_extensions.sql` (a preload-only "
            "one also needs shared_preload_libraries + restart)",
        )
    return Check("optional extensions", True, detail)


def _stale_ingestion_runs() -> Check:
    """Report stale runs without changing operational state.

    ``mlb doctor`` is deliberately safe to run in monitoring and CI.  An
    owner can explicitly repair these rows with ``mlb repair-runs``.
    """
    with get_connection() as conn:
        try:
            stale = ingest.stale_runs(conn)
        except psycopg.errors.UndefinedTable:
            conn.rollback()
            return Check(
                "stale ingestion runs",
                True,
                "meta.ingestion_run doesn't exist yet — nothing to check",
            )
    if not stale:
        return Check("stale ingestion runs", True, "none found")
    names = ", ".join(f"{r['source']} ({r['mode']}, pid {r['pid']})" for r in stale)
    return Check(
        "stale ingestion runs", False, f"{len(stale)} found: {names} — run `mlb repair-runs`"
    )


def _metric_catalog_in_sync() -> Check:
    """Confirms `meta.metric`'s row count matches the number of
    `mlb_baseball/metrics/*.yaml` entries on disk (metric-catalog, ADR-291).

    Cheap by design: a count comparison, not a full re-validation of every
    entry (that's `scripts/check_metric_catalog.py`'s job in CI). Skips
    cleanly, like `_stale_ingestion_runs` above, on a database that hasn't
    run `mlb migrate` far enough to have `meta.metric` yet -- a fresh clone
    or a database mid-migration should not see doctor fail here.
    """
    yaml_count = len(list(catalog.METRICS_DIR.glob("*.yaml")))
    with get_connection() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM meta.metric")
                (row_count,) = fetch_one(cur)
        except psycopg.errors.UndefinedTable:
            conn.rollback()
            return Check(
                "metric catalog",
                True,
                "meta.metric doesn't exist yet — nothing to check",
            )
    if row_count != yaml_count:
        return Check(
            "metric catalog",
            False,
            f"meta.metric has {row_count} rows but {yaml_count} "
            "mlb_baseball/metrics/*.yaml files exist — run `mlb catalog build`",
        )
    return Check("metric catalog", True, f"{row_count} rows, in sync with metrics/*.yaml")


def _workflow_lock_state() -> Check:
    """Expose a live workflow conflict without changing its owner or state.

    A single-bigint pg_advisory_lock/pg_advisory_lock_shared's key is split
    across pg_locks.classid (high 32 bits) and .objid (low 32 bits),
    objsubid=1 marking this form -- matching only on objid could in
    principle match a different advisory lock sharing the same low 32
    bits. Verified directly against a real held lock: reconstructing
    (classid << 32 | objid) reproduces hashtext(key)::bigint exactly,
    including the negative-hashtext case a key like this one can produce.
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT a.pid, a.state
            FROM pg_locks l
            JOIN pg_stat_activity a ON a.pid = l.pid
            WHERE l.locktype = 'advisory'
              AND l.objsubid = 1
              AND (l.classid::bigint << 32) | l.objid::bigint
                  = hashtext('mlb-workflow:raw-core-model')::bigint
              AND l.granted AND a.pid <> pg_backend_pid()
            ORDER BY a.pid
            """
        )
        holders = cur.fetchall()
    if not holders:
        return Check("workflow lock", True, "no active raw/core/model workflow")
    details = ", ".join(f"pid {pid} ({state})" for pid, state in holders)
    return Check(
        "workflow lock",
        False,
        f"active workflow lock held by {details} — wait for it to finish; "
        "do not start ingest/conform/model",
    )


SILENT_RUN_GAP = "15 minutes"


def _silent_runs() -> Check:
    """Fails for a running job that reports progress (``items_planned`` set) but has
    gone quiet; jobs that never report are not judged (see meta.stuck_runs)."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT run_id, source, mode, last_progress_at, items_done, items_planned, "
            "silent_seconds FROM meta.stuck_runs(%s::interval)",
            (SILENT_RUN_GAP,),
        )
        rows = cur.fetchall()
    if not rows:
        return Check("silent ingestion runs", True, "no reporting run has gone quiet")
    detail = "; ".join(
        f"run {run_id} {source}/{mode}: {done or 0}/{planned} items, last progress "
        f"{last or 'never'} ({round(float(silent) / 60)} min ago)"
        for run_id, source, mode, last, done, planned, silent in rows
    )
    return Check("silent ingestion runs", False, detail)


def _market_time_series() -> Check:
    """Report (never fail on) the optional market time-series store.

    Read-only and catalogue-only: it reads ``pg_class.reltuples`` and Timescale
    metadata, never ``count(*)`` over the 100+ GB histories. A stock PostgreSQL
    database is a valid state, so this check is informational unless the
    Timescale conversion is half-done (a hypertable with compression disabled).
    """
    from mlb_baseball import market_store

    with get_connection() as conn:
        with conn.cursor() as cur:
            has_extension = market_store.extension_installed(cur)
        rows = market_store.status(conn)
    present = [row for row in rows if row.exists]
    hypertables = [row for row in present if row.hypertable]
    uncompressed = [row.table for row in hypertables if not row.compression_enabled]
    detail = (
        f"{len(present)}/{len(rows)} tables present, "
        f"{'TimescaleDB' if has_extension else 'plain PostgreSQL'}, "
        f"{len(hypertables)} hypertable(s)"
    )
    if uncompressed:
        detail += f"; compression off on {', '.join(uncompressed)}"
    return Check("market time series", True, detail)


# (name, check_fn) — every entry runs independently and defensively: a bug or
# an unexpected DB state in any one check must never prevent the rest from
# reporting, since that's exactly the "doctor itself is broken" failure mode
# this command exists to avoid for every *other* part of the system.
_CORE_CHECKS = [
    ("required schemas", _required_schemas_exist),
    ("migrations", _migrations_up_to_date),
    ("downloads directory", _downloads_directory_ok),
    ("pg_stat_statements", _pg_stat_statements_enabled),
    ("analytics extensions", _analytics_extensions_enabled),
    ("optional extensions", _optional_extensions),
    ("market time series", _market_time_series),
    ("stale ingestion runs", _stale_ingestion_runs),
    ("silent ingestion runs", _silent_runs),
    ("metric catalog", _metric_catalog_in_sync),
    ("workflow lock", _workflow_lock_state),
    ("never-vacuumed tables", check_never_vacuumed),
]


def _errored(name: str, detail: str) -> Check:
    """A check that crashed is an ERROR: the state is unknown, so never a pass."""
    return Check(name, False, detail, error=True)


def summarize(checks: list[Check]) -> str:
    """One-line totals; crashed checks are counted apart from failed ones."""
    errored = sum(1 for c in checks if c.error)
    failed = sum(1 for c in checks if not c.ok and not c.error)
    passed = len(checks) - failed - errored
    line = f"{passed}/{len(checks)} checks passed"
    if failed:
        line += f", {failed} failed"
    if errored:
        line += f", {errored} errored"
    return line


def run() -> list[Check]:
    db_check = _database_reachable()
    if not db_check.ok:
        return [db_check]  # nothing else can run without a DB connection

    checks = [db_check]
    for name, check_fn in _CORE_CHECKS:
        try:
            checks.append(check_fn())
        except Exception as exc:
            checks.append(_errored(name, f"check raised: {exc}"))

    for name, connector in CONNECTORS.items():
        health_check = getattr(connector, "health_check", None)
        if health_check is None:
            checks.append(Check(f"{name} connector", False, "no health_check() defined"))
            continue
        try:
            checks.extend(health_check())
        except Exception as exc:
            # One connector's health_check() blowing up (e.g. querying a table
            # that's never been bootstrapped) shouldn't blind doctor to every
            # other connector's health — report it as a failed check instead.
            checks.append(_errored(f"{name} connector", f"health_check() raised: {exc}"))

    # conform.py isn't in CONNECTORS — it has no bootstrap()/update() (it
    # transforms already-ingested raw data rather than fetching from a
    # source), so it's checked here directly instead of through the
    # connector loop above.
    try:
        checks.extend(conform.health_check())
    except Exception as exc:
        checks.append(_errored("core connector", f"health_check() raised: {exc}"))

    # Same reasoning as conform.py above -- model has no bootstrap()/
    # update(), it's not in CONNECTORS.
    try:
        checks.extend(model.health_check())
    except Exception as exc:
        checks.append(_errored("model", f"health_check() raised: {exc}"))

    # Reporting is a separate derived stage, like conformance and model
    # building rather than a network connector.  It must be visible in the
    # one-command operational picture too.
    try:
        checks.extend(report.health_check())
    except Exception as exc:
        checks.append(_errored("report", f"health_check() raised: {exc}"))

    # The DuckDB feature store (feature-store-v1) is a derived build stage too
    # -- `mlb build` writes it, and it lives outside PostgreSQL.
    try:
        from mlb_baseball import feat

        checks.extend(feat.health_check())
    except Exception as exc:
        checks.append(_errored("feat", f"health_check() raised: {exc}"))

    try:
        checks.extend(experiment.health_check())
    except Exception as exc:
        checks.append(_errored("experiment", f"health_check() raised: {exc}"))

    try:
        checks.extend(feature_select_stepwise.health_check())
    except Exception as exc:
        checks.append(_errored("feature_select_stepwise", f"health_check() raised: {exc}"))

    from mlb_baseball import serve
    from mlb_baseball.model import (
        arm_slot,
        babip,
        backtest,
        bullpen,
        calibration,
        drift,
        heatmap,
        hedge,
        neural,
        nrfi,
        parlay,
        portfolio,
        props,
        ros,
        season,
        shop,
        simulate,
        stack,
        stuff,
        tunnel,
        vaa,
    )

    try:
        checks.extend(serve.health_check())
    except Exception as exc:
        checks.append(_errored("serve", f"health_check() raised: {exc}"))

    try:
        checks.extend(simulate.health_check())
    except Exception as exc:
        checks.append(_errored("simulate", f"health_check() raised: {exc}"))

    try:
        checks.extend(props.health_check())
    except Exception as exc:
        checks.append(_errored("props", f"health_check() raised: {exc}"))

    try:
        checks.extend(season.health_check())
    except Exception as exc:
        checks.append(_errored("season", f"health_check() raised: {exc}"))

    try:
        checks.extend(portfolio.health_check())
    except Exception as exc:
        checks.append(_errored("portfolio", f"health_check() raised: {exc}"))
    from mlb_baseball import export, research

    try:
        checks.extend(research.health_check())
    except Exception as exc:
        checks.append(_errored("research", f"health_check() raised: {exc}"))
    try:
        checks.extend(export.health_check())
    except Exception as exc:
        checks.append(_errored("export", f"health_check() raised: {exc}"))
    try:
        checks.extend(calibration.health_check())
    except Exception as exc:
        checks.append(_errored("calibration", f"health_check() raised: {exc}"))
    try:
        checks.extend(drift.health_check())
    except Exception as exc:
        checks.append(_errored("drift", f"health_check() raised: {exc}"))
    try:
        checks.extend(backtest.health_check())
    except Exception as exc:
        checks.append(_errored("backtest", f"health_check() raised: {exc}"))
    try:
        checks.extend(ros.health_check())
    except Exception as exc:
        checks.append(_errored("ros", f"health_check() raised: {exc}"))
    try:
        checks.extend(stack.health_check())
    except Exception as exc:
        checks.append(_errored("stack", f"health_check() raised: {exc}"))
    try:
        checks.extend(parlay.health_check())
    except Exception as exc:
        checks.append(_errored("parlay", f"health_check() raised: {exc}"))
    try:
        checks.extend(stuff.health_check())
    except Exception as exc:
        checks.append(_errored("stuff", f"health_check() raised: {exc}"))
    try:
        checks.extend(heatmap.health_check())
    except Exception as exc:
        checks.append(_errored("heatmap", f"health_check() raised: {exc}"))
    try:
        checks.extend(neural.health_check())
    except Exception as exc:
        checks.append(_errored("neural", f"health_check() raised: {exc}"))
    try:
        checks.extend(pipeline.health_check())
    except Exception as exc:
        checks.append(_errored("pipeline", f"health_check() raised: {exc}"))
    try:
        checks.extend(visual.health_check())
    except Exception as exc:
        checks.append(_errored("visual", f"health_check() raised: {exc}"))
    try:
        checks.extend(hedge.health_check())
    except Exception as exc:
        checks.append(_errored("hedge", f"health_check() raised: {exc}"))
    try:
        checks.extend(bullpen.health_check())
    except Exception as exc:
        checks.append(_errored("bullpen", f"health_check() raised: {exc}"))
    try:
        checks.extend(arm_slot.health_check())
    except Exception as exc:
        checks.append(_errored("arm_slot", f"health_check() raised: {exc}"))
    try:
        checks.extend(babip.health_check())
    except Exception as exc:
        checks.append(_errored("babip", f"health_check() raised: {exc}"))
    try:
        checks.extend(vaa.health_check())
    except Exception as exc:
        checks.append(_errored("vaa", f"health_check() raised: {exc}"))
    try:
        checks.extend(nrfi.health_check())
    except Exception as exc:
        checks.append(_errored("nrfi", f"health_check() raised: {exc}"))
    try:
        checks.extend(tunnel.health_check())
    except Exception as exc:
        checks.append(_errored("tunnel", f"health_check() raised: {exc}"))
    try:
        checks.extend(api.health_check())
    except Exception as exc:
        checks.append(_errored("api", f"health_check() raised: {exc}"))
    try:
        checks.extend(shop.health_check())
    except Exception as exc:
        checks.append(_errored("shop", f"health_check() raised: {exc}"))
    try:
        checks.extend(daemon.health_check())
    except Exception as exc:
        checks.append(_errored("daemon", f"health_check() raised: {exc}"))

    # backup.py has no bootstrap()/update() either -- it's an operational
    # tool, not a data source, but a missing pg_dump/psql should still show
    # up here rather than as a surprise the first time someone runs
    # `mlb backup`.
    try:
        checks.extend(backup.health_check())
    except Exception as exc:
        checks.append(_errored("backup", f"health_check() raised: {exc}"))

    return checks
