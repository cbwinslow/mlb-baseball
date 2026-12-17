"""Real PostgreSQL coverage for the optional market time-series store.

These tests use tiny throwaway tables with the real names `market_store.py`
targets, so the catalog queries, plan and index path run against actual
PostgreSQL semantics. TimescaleDB is optional: the tests assert the plain
PostgreSQL contract and only mention Timescale where the server has it.
"""

from mlb_baseball import market_store


def _create_text_table(conn, *, table: str, columns: str) -> None:
    with conn.cursor() as cur:
        cur.execute(f"DROP TABLE IF EXISTS {table}")
        cur.execute(f"CREATE TABLE {table} ({columns})")
    conn.commit()


def test_status_reports_a_missing_market_table_without_creating_it(db_conn):
    with db_conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS raw.kalshi_candle")
    db_conn.commit()

    rows = market_store.status(db_conn, tables=["raw.kalshi_candle"])

    assert [row.exists for row in rows] == [False]
    assert "run `mlb bootstrap`" in market_store.format_status(rows, has_extension=False)


def test_status_and_plan_describe_a_plain_text_market_table(db_conn, drop_tables_after):
    drop_tables_after("raw.kalshi_candle")
    _create_text_table(db_conn, table="raw.kalshi_candle", columns="ticker text, ts text")
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO raw.kalshi_candle VALUES ('KX-1', '1760000000'), ('KX-1', NULL)")
    db_conn.commit()

    row = market_store.status(db_conn, tables=["raw.kalshi_candle"])[0]

    assert row.exists
    assert row.time_type == "text"
    assert not row.has_composite_index
    assert row.approx_rows is not None

    steps = market_store.plan(db_conn, tables=["raw.kalshi_candle"])

    assert any("create index kalshi_candle_ticker_ts_idx" in step for step in steps)
    # The type conversion is only planned when TimescaleDB is usable.
    with db_conn.cursor() as cur:
        has_timescale = market_store.extension_available(cur)
    assert any("alter ts text -> bigint" in step for step in steps) is has_timescale


def test_enable_creates_the_composite_index_and_is_idempotent(db_conn, drop_tables_after):
    drop_tables_after("raw.kalshi_candle")
    _create_text_table(db_conn, table="raw.kalshi_candle", columns="ticker text, ts text")
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO raw.kalshi_candle VALUES ('KX-1', '1760000000')")
    db_conn.commit()

    market_store.enable(db_conn, tables=["raw.kalshi_candle"])
    first = market_store.status(db_conn, tables=["raw.kalshi_candle"])[0]
    assert first.has_composite_index

    market_store.enable(db_conn, tables=["raw.kalshi_candle"])
    second = market_store.status(db_conn, tables=["raw.kalshi_candle"])[0]

    assert second.has_composite_index
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.kalshi_candle")
        assert cur.fetchone()[0] == 1


def test_enable_refuses_to_cast_unparseable_timestamps(db_conn, drop_tables_after):
    # The declared safety rule: never silently turn a bad observation into a
    # NULL/zero. The check must fire before the ALTER, so the table keeps its
    # text type and its row.
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb')"
        )
        if not cur.fetchone()[0]:
            return  # nothing to test on a server without the package

    drop_tables_after("raw.polymarket_snapshot")
    _create_text_table(
        db_conn,
        table="raw.polymarket_snapshot",
        columns="market_id text, captured_at text",
    )
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO raw.polymarket_snapshot VALUES ('m1', 'not-a-timestamp')")
    db_conn.commit()

    try:
        market_store.enable(db_conn, tables=["raw.polymarket_snapshot"])
    except RuntimeError as exc:
        assert "cannot be cast" in str(exc)
        assert "not-a-timestamp" not in str(exc)  # it names the query, not the row dump
    else:
        # If the server has the package but cannot create the extension
        # (a managed database may forbid it), plain-Postgres indexing is the
        # documented fallback and no cast happens.
        row = market_store.status(db_conn, tables=["raw.polymarket_snapshot"])[0]
        assert row.time_type == "text"
