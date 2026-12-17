"""Optional TimescaleDB storage for the Kalshi/Polymarket time series.

The raw market tables are deliberately source-faithful text tables written by
``load.append_dataframe``.  That keeps ingestion portable, but it is the wrong
shape for the two large histories:

======================  ==========  ==================================
table                   production  query shape
======================  ==========  ==================================
raw.polymarket_price    ~110 GB     one token's price series over time
raw.kalshi_candle       ~43 GB      one ticker's candles over time
raw.polymarket_snapshot ~1.5 GB     open-market quotes every 15 minutes
raw.kalshi_snapshot     ~0.9 GB     open-market quotes every 15 minutes
======================  ==========  ==================================

This module is the *optional* optimisation layer.  PostgreSQL remains the
system of record and a stock PostgreSQL 16 server keeps working: the same
command creates the composite ``(entity, time DESC)`` B-tree indexes that make
single-market history queries fast without any extension.  When TimescaleDB is
installed it additionally converts each table to a hypertable (time-based
chunks) and enables native compression, cutting the on-disk size substantially
and keeping per-market queries chunk-excluded instead of scanning a whole
history.

Why this is a separate command instead of a numbered migration
--------------------------------------------------------------
The raw tables do not exist until a connector has run, and converting 110 GB of
history is a long, disk-hungry, one-time maintenance operation.  A migration
must be fast, safe and always-on; this is neither.  New users run
``mlb market-store enable`` once after the catalog bootstrap (``mlb setup``
does it for them); existing databases run it in a maintenance window.  The
command is idempotent, prints what it will do first (``--dry-run``), and never
drops or rewrites rows except for the documented column type change.

Compression policy: 30 days, not 7
----------------------------------
Snapshots are only ever appended at the current time, so a short window would
be safe for them.  The two backfill tables are different: ``mlb ingest <market>
--mode backfill`` can still write windows from months ago, and TimescaleDB
rejects an insert into a compressed chunk.  A 30-day window keeps the active
backfill region uncompressed while still compressing the settled history, which
is where the space is.  Run the backfills *before* enabling the store.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal

import psycopg

from mlb_baseball.db import get_connection

logger = logging.getLogger(__name__)

TimeType = Literal["bigint", "timestamptz"]


@dataclass(frozen=True)
class MarketTable:
    """One raw market time series and how to index/compress it."""

    table: str
    time_column: str
    time_type: TimeType
    segment_by: str
    chunk_interval: str = "7 days"
    compress_after: str = "30 days"

    @property
    def label(self) -> str:
        return f"{self.table}({self.segment_by}, {self.time_column})"

    @property
    def index_name(self) -> str:
        short = self.table.split(".", 1)[1]
        return f"{short}_{self.segment_by}_{self.time_column}_idx"


# Ordered smallest first: a failure on a small table is cheap to diagnose
# before the 110 GB one starts rewriting.
TABLES: tuple[MarketTable, ...] = (
    MarketTable("raw.kalshi_snapshot", "captured_at", "timestamptz", "ticker"),
    MarketTable("raw.polymarket_snapshot", "captured_at", "timestamptz", "market_id"),
    MarketTable("raw.kalshi_candle", "ts", "bigint", "ticker"),
    MarketTable("raw.polymarket_price", "ts", "bigint", "clob_token_id"),
)

TABLES_BY_NAME = {spec.table: spec for spec in TABLES}


@dataclass
class TableStatus:
    table: str
    exists: bool
    time_type: str = ""
    hypertable: bool = False
    compression_enabled: bool = False
    compressed_chunks: int = 0
    total_chunks: int = 0
    approx_rows: int | None = None
    size: str = ""
    has_composite_index: bool = False


def _fetchone(cur: psycopg.Cursor) -> tuple[Any, ...]:
    """Fetch the one row a catalog query must return, without ``None`` indexing."""
    row = cur.fetchone()
    if row is None:
        raise RuntimeError("expected one row from a catalog query that returned none")
    return row


def extension_available(cur: psycopg.Cursor) -> bool:
    """True when the server has the TimescaleDB package, whether or not the
    current database has created the extension yet."""
    cur.execute("SELECT EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb')")
    return bool(_fetchone(cur)[0])


def extension_installed(cur: psycopg.Cursor) -> bool:
    cur.execute("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb')")
    return bool(_fetchone(cur)[0])


def _install_extension(cur: psycopg.Cursor) -> bool:
    """Create the extension if the server has it. Returns whether it is usable.

    On a managed server the database owner may not be allowed to create
    extensions; that is not a reason to fail the whole command, because the
    plain-Postgres indexes below still work.
    """
    if extension_installed(cur):
        return True
    if not extension_available(cur):
        return False
    try:
        cur.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE")
        return True
    except psycopg.Error as exc:
        # The failed statement aborted the transaction; clear it so the
        # plain-PostgreSQL fallback can still commit its index work.
        cur.connection.rollback()
        logger.warning("timescaledb: present on the server but could not be created (%s)", exc)
        return False


def _relation_columns(cur: psycopg.Cursor, table: str) -> dict[str, str]:
    schema, name = table.split(".", 1)
    cur.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s",
        (schema, name),
    )
    return {row[0]: row[1] for row in cur.fetchall()}


def _is_hypertable(cur: psycopg.Cursor, table: str) -> bool:
    schema, name = table.split(".", 1)
    cur.execute(
        "SELECT EXISTS (SELECT 1 FROM timescaledb_information.hypertables "
        "WHERE hypertable_schema = %s AND hypertable_name = %s)",
        (schema, name),
    )
    return bool(_fetchone(cur)[0])


def _compression_state(cur: psycopg.Cursor, table: str) -> tuple[bool, int, int]:
    schema, name = table.split(".", 1)
    cur.execute(
        "SELECT compression_enabled FROM timescaledb_information.hypertables "
        "WHERE hypertable_schema = %s AND hypertable_name = %s",
        (schema, name),
    )
    row = cur.fetchone()
    if row is None:
        return False, 0, 0
    cur.execute(
        """
        SELECT count(*) AS total, count(*) FILTER (WHERE is_compressed) AS compressed
        FROM timescaledb_information.chunks
        WHERE hypertable_schema = %s AND hypertable_name = %s
        """,
        (schema, name),
    )
    total, compressed = cur.fetchone() or (0, 0)
    return bool(row[0]), int(compressed), int(total)


def status(
    conn: psycopg.Connection | None = None, tables: list[str] | None = None
) -> list[TableStatus]:
    """Read-only catalogue facts for the market time series.

    Uses ``pg_class.reltuples`` rather than ``count(*)``: this is a status
    report, and an exact count of 110 GB is the slow query this module exists
    to avoid.
    """
    specs = _select(tables)
    owned = conn is None
    conn = conn or get_connection()
    try:
        with conn.cursor() as cur:
            has_ts = extension_installed(cur)
            out: list[TableStatus] = []
            for spec in specs:
                cur.execute("SELECT to_regclass(%s)", (spec.table,))
                if _fetchone(cur)[0] is None:
                    out.append(TableStatus(spec.table, exists=False))
                    continue
                columns = _relation_columns(cur, spec.table)
                schema, name = spec.table.split(".", 1)
                cur.execute(
                    "SELECT c.reltuples::bigint, pg_size_pretty(pg_total_relation_size(c.oid)) "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = %s AND c.relname = %s",
                    (schema, name),
                )
                approx, size = cur.fetchone() or (None, "")
                cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM pg_indexes WHERE schemaname = %s "
                    "AND tablename = %s AND indexname = %s)",
                    (schema, name, spec.index_name),
                )
                has_index = bool(_fetchone(cur)[0])
                hypertable = has_ts and _is_hypertable(cur, spec.table)
                compression = False
                compressed = total = 0
                if hypertable:
                    compression, compressed, total = _compression_state(cur, spec.table)
                out.append(
                    TableStatus(
                        table=spec.table,
                        exists=True,
                        time_type=columns.get(spec.time_column, ""),
                        hypertable=hypertable,
                        compression_enabled=compression,
                        compressed_chunks=compressed,
                        total_chunks=total,
                        approx_rows=int(approx) if approx is not None else None,
                        size=size,
                        has_composite_index=has_index,
                    )
                )
            return out
    finally:
        if owned:
            conn.close()


def _select(tables: list[str] | None) -> tuple[MarketTable, ...]:
    if not tables:
        return TABLES
    unknown = sorted(set(tables) - set(TABLES_BY_NAME))
    if unknown:
        raise ValueError(
            f"unknown market table(s): {', '.join(unknown)}; "
            f"choose from {', '.join(sorted(TABLES_BY_NAME))}"
        )
    return tuple(spec for spec in TABLES if spec.table in set(tables))


def _bad_time_expression(spec: MarketTable) -> str:
    """SQL predicate that is true for a value the target type cannot accept.

    Kept narrow and explicit.  An ISO timestamp must start with a date; an
    epoch value must be a plain integer.  An empty string is treated as NULL by
    the ``USING NULLIF(...)`` cast and is therefore not "bad" — it is an honest
    missing observation, never a zero.
    """
    column = f'"{spec.time_column}"'
    if spec.time_type == "bigint":
        return f"({column} IS NOT NULL AND {column} <> '' AND {column} !~ '^-?[0-9]+$')"
    return (
        f"({column} IS NOT NULL AND {column} <> '' AND "
        f"{column} !~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}')"
    )


def _count_bad_times(conn: psycopg.Connection, spec: MarketTable) -> int:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {spec.table} WHERE {_bad_time_expression(spec)}")
        return int(_fetchone(cur)[0])


def _time_expression(spec: MarketTable) -> str:
    return f"NULLIF(\"{spec.time_column}\", '')::{spec.time_type}"


def _plan(spec: MarketTable, status_row: TableStatus, has_ts: bool) -> list[str]:
    """Human-readable steps ``enable`` will take for one table."""
    steps: list[str] = []
    if not status_row.exists:
        return [f"{spec.table}: not created yet — run `mlb bootstrap` first"]
    if not status_row.has_composite_index:
        steps.append(
            f"{spec.table}: create index {spec.index_name} on "
            f"({spec.segment_by}, {spec.time_column} DESC)"
        )
    if has_ts:
        if status_row.time_type != spec.time_type:
            steps.append(
                f"{spec.table}: alter {spec.time_column} text -> {spec.time_type} "
                "(rewrites the table; needs free disk roughly equal to its size)"
            )
        if not status_row.hypertable:
            steps.append(
                f"{spec.table}: convert to TimescaleDB hypertable "
                f"(chunk_time_interval '{spec.chunk_interval}')"
            )
        if not status_row.compression_enabled:
            steps.append(
                f"{spec.table}: enable compression "
                f"(segmentby {spec.segment_by}, orderby {spec.time_column} DESC, "
                f"compress after {spec.compress_after})"
            )
    else:
        steps.append(
            f"{spec.table}: TimescaleDB not available — plain PostgreSQL indexes only "
            "(install the extension for compression)"
        )
    return steps


def plan(
    conn: psycopg.Connection,
    tables: list[str] | None = None,
    *,
    extension: bool | None = None,
) -> list[str]:
    """Exactly what :func:`enable` would do, without changing anything.

    ``extension=None`` asks the server whether TimescaleDB *could* be used,
    which is the right question for a dry run. After applying, :func:`enable`
    passes the answer that actually held so the summary never advertises a
    conversion that was not performed.
    """
    specs = _select(tables)
    current = {row.table: row for row in status(conn, tables=[spec.table for spec in specs])}
    with conn.cursor() as cur:
        has_ts = extension_available(cur) if extension is None else extension
    steps: list[str] = []
    for spec in specs:
        steps.extend(_plan(spec, current[spec.table], has_ts))
    return steps


def enable(
    conn: psycopg.Connection | None = None,
    tables: list[str] | None = None,
    *,
    dry_run: bool = False,
) -> list[str]:
    """Idempotently make the market time series fast and (optionally) compressed.

    Returns the actions taken (or that would be taken). Safe to re-run: every
    step is conditional on the current catalogue state. Statements commit
    individually, so an interrupted conversion can be resumed by running the
    command again.
    """
    specs = _select(tables)
    owned = conn is None
    conn = conn or get_connection()
    original_autocommit = conn.autocommit
    try:
        current = {row.table: row for row in status(conn, tables=[spec.table for spec in specs])}

        if dry_run:
            # A dry run must not create the extension either: report what the
            # server makes possible, and change nothing.
            with conn.cursor() as cur:
                has_ts = extension_available(cur)
            steps: list[str] = []
            for spec in specs:
                steps.extend(_plan(spec, current[spec.table], has_ts))
            return steps

        with conn.cursor() as cur:
            has_ts = _install_extension(cur)
        conn.commit()

        for spec in specs:
            row = current[spec.table]
            if not row.exists:
                continue
            if has_ts:
                _prepare_timescale_table(conn, spec)
            else:
                _ensure_index(conn, spec)
        return plan(conn, tables=[spec.table for spec in specs], extension=has_ts)
    finally:
        # Assigning autocommit re-checks the transaction status even when the
        # value is unchanged; only touch it when it actually differs.
        if conn.autocommit != original_autocommit:
            conn.rollback()
            conn.autocommit = original_autocommit
        if owned:
            conn.close()


def _ensure_index(conn: psycopg.Connection, spec: MarketTable) -> None:
    """Composite lookup index, built concurrently so live ingestion is not blocked.

    ``CREATE INDEX CONCURRENTLY`` cannot run inside a transaction block; the
    connection is in autocommit mode for the duration of :func:`enable`.
    """
    schema, _ = spec.table.split(".", 1)
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (f"{schema}.{spec.index_name}",))
        if _fetchone(cur)[0] is not None:
            return
    # CREATE INDEX CONCURRENTLY cannot run inside a transaction block, and
    # psycopg refuses to change autocommit while one is open (status() above
    # just opened a read transaction).
    conn.commit()
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(
                f'CREATE INDEX CONCURRENTLY IF NOT EXISTS "{spec.index_name}" '
                f'ON {spec.table} ("{spec.segment_by}", "{spec.time_column}" DESC)'
            )
        logger.info("%s: composite index ready", spec.table)
    finally:
        # CREATE INDEX CONCURRENTLY leaves the connection idle in autocommit
        # mode; a failure leaves it in a failed transaction, which must be
        # rolled back before autocommit can be turned off again.
        if conn.autocommit:
            conn.rollback()
            conn.autocommit = False


def _prepare_timescale_table(conn: psycopg.Connection, spec: MarketTable) -> None:
    """Convert one table in place: type, index, hypertable, compression policy."""
    event_row = next(row for row in status(conn, tables=[spec.table]))
    with conn.cursor() as cur:
        if event_row.time_type != spec.time_type:
            bad = _count_bad_times(conn, spec)
            if bad:
                raise RuntimeError(
                    f"{spec.table}: {bad} {spec.time_column} values cannot be cast to "
                    f"{spec.time_type}; nothing was changed. Inspect them with:\n"
                    f"  SELECT {spec.time_column}, count(*) FROM {spec.table} "
                    f"WHERE {_bad_time_expression(spec)} GROUP BY 1 ORDER BY 2 DESC LIMIT 20"
                )
            logger.info(
                "%s: altering %s to %s (rewriting the table)",
                spec.table,
                spec.time_column,
                spec.time_type,
            )
            cur.execute(
                f'ALTER TABLE {spec.table} ALTER COLUMN "{spec.time_column}" '
                f"TYPE {spec.time_type} USING {_time_expression(spec)}"
            )
            conn.commit()

    _ensure_index(conn, spec)

    if not event_row.hypertable:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT create_hypertable(%s, %s, chunk_time_interval => %s::interval, "
                "migrate_data => TRUE)",
                (spec.table, spec.time_column, spec.chunk_interval),
            )
        conn.commit()
        logger.info("%s: hypertable created", spec.table)

    # Compression policy is independent of the hypertable creation so a
    # TimescaleDB Toolkit-like packaging difference can still leave the store
    # usable (it only loses the space saving).
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"ALTER TABLE {spec.table} SET ("
                "timescaledb.compress, "
                f"timescaledb.compress_segmentby = '{spec.segment_by}', "
                f"timescaledb.compress_orderby = '{spec.time_column} DESC')"
            )
            cur.execute(
                "SELECT add_compression_policy(%s, %s::interval, if_not_exists => TRUE)",
                (spec.table, spec.compress_after),
            )
        conn.commit()
        logger.info("%s: compression after %s", spec.table, spec.compress_after)
    except psycopg.Error as exc:
        conn.rollback()
        logger.warning("%s: hypertable ready but compression policy failed (%s)", spec.table, exc)


def format_status(rows: list[TableStatus], *, has_extension: bool) -> str:
    """One line per table for the CLI."""
    lines = [
        "TimescaleDB extension: "
        + ("installed" if has_extension else "not installed (plain PostgreSQL)"),
    ]
    for row in rows:
        if not row.exists:
            lines.append(f"{row.table}: missing (run `mlb bootstrap`)")
            continue
        state = "hypertable" if row.hypertable else "plain table"
        compression = (
            f", compression on ({row.compressed_chunks}/{row.total_chunks} chunks)"
            if row.compression_enabled
            else ", compression off"
        )
        index = "composite index" if row.has_composite_index else "NO composite index"
        approx = f"~{row.approx_rows:,} rows" if row.approx_rows is not None else "unknown rows"
        lines.append(
            f"{row.table}: {state}, {row.time_type or 'no time column'}{compression}, "
            f"{index}, {approx}, {row.size}"
        )
    return "\n".join(lines)
