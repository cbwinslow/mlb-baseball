"""Pure planning/formatting tests for the optional market time-series store.

`market_store.status()`/`enable()` need real PostgreSQL (see
tests/integration/test_market_store.py); these tests pin the part that decides
what those commands will do, so a wrong plan is caught without a database.
"""

import pytest

from mlb_baseball import market_store
from mlb_baseball.market_store import TableStatus


def test_catalog_covers_the_four_large_market_series():
    assert [spec.table for spec in market_store.TABLES] == [
        "raw.kalshi_snapshot",
        "raw.polymarket_snapshot",
        "raw.kalshi_candle",
        "raw.polymarket_price",
    ]


def test_catalog_is_ordered_smallest_first():
    # A failure on a snapshot (about a gigabyte) should surface before the
    # 110 GB price history starts rewriting.
    assert market_store.TABLES[0].table.endswith("_snapshot")
    assert market_store.TABLES[-1].table == "raw.polymarket_price"


def test_every_catalog_entry_names_its_real_time_and_segment_columns():
    by_table = {spec.table: spec for spec in market_store.TABLES}
    price = by_table["raw.polymarket_price"]
    candle = by_table["raw.kalshi_candle"]

    assert (price.segment_by, price.time_column) == ("clob_token_id", "ts")
    assert (candle.segment_by, candle.time_column) == ("ticker", "ts")
    for snapshot in ("raw.kalshi_snapshot", "raw.polymarket_snapshot"):
        assert by_table[snapshot].time_column == "captured_at"
        assert by_table[snapshot].time_type == "timestamptz"


def test_select_defaults_to_every_table():
    assert market_store._select(None) == market_store.TABLES
    assert market_store._select([]) == market_store.TABLES


def test_select_returns_requested_tables_in_catalog_order():
    selected = market_store._select(["raw.polymarket_price", "raw.kalshi_snapshot"])
    assert [spec.table for spec in selected] == ["raw.kalshi_snapshot", "raw.polymarket_price"]


def test_select_rejects_an_unknown_table_and_lists_the_valid_ones():
    with pytest.raises(ValueError, match=r"unknown market table\(s\): raw.nope"):
        market_store._select(["raw.nope"])
    with pytest.raises(ValueError, match="raw.kalshi_candle"):
        market_store._select(["raw.nope"])


def test_time_expression_treats_empty_text_as_null_not_zero():
    spec = market_store.TABLES_BY_NAME["raw.kalshi_candle"]
    assert market_store._time_expression(spec) == "NULLIF(\"ts\", '')::bigint"


@pytest.mark.parametrize(
    ("table", "predicate"),
    [
        ("raw.kalshi_candle", "!~ '^-?[0-9]+$'"),
        ("raw.polymarket_snapshot", "!~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'"),
    ],
)
def test_bad_time_expression_ignores_null_and_empty_values(table, predicate):
    spec = market_store.TABLES_BY_NAME[table]
    expression = market_store._bad_time_expression(spec)
    assert "IS NOT NULL" in expression
    assert "<> ''" in expression
    assert predicate in expression


def test_plan_starts_with_bootstrap_when_the_table_does_not_exist():
    spec = market_store.TABLES_BY_NAME["raw.kalshi_candle"]
    steps = market_store._plan(spec, TableStatus(spec.table, exists=False), has_ts=True)
    assert steps == ["raw.kalshi_candle: not created yet — run `mlb bootstrap` first"]


def test_plan_on_plain_postgres_creates_the_index_and_explains_the_fallback():
    spec = market_store.TABLES_BY_NAME["raw.kalshi_candle"]
    status = TableStatus(spec.table, exists=True, time_type="text")

    steps = market_store._plan(spec, status, has_ts=False)

    assert any("create index kalshi_candle_ticker_ts_idx" in step for step in steps)
    assert any("plain PostgreSQL indexes only" in step for step in steps)
    assert not any("hypertable" in step for step in steps)


def test_plan_with_timescale_lists_every_conversion_step():
    spec = market_store.TABLES_BY_NAME["raw.kalshi_candle"]
    status = TableStatus(spec.table, exists=True, time_type="text")

    steps = market_store._plan(spec, status, has_ts=True)

    assert any("create index" in step for step in steps)
    assert any("alter ts text -> bigint" in step for step in steps)
    assert any("convert to TimescaleDB hypertable" in step for step in steps)
    assert any("enable compression" in step for step in steps)
    assert any("compress after 30 days" in step for step in steps)


def test_plan_is_empty_when_a_table_is_already_fully_configured():
    spec = market_store.TABLES_BY_NAME["raw.kalshi_candle"]
    status = TableStatus(
        spec.table,
        exists=True,
        time_type="bigint",
        hypertable=True,
        compression_enabled=True,
        has_composite_index=True,
    )
    assert market_store._plan(spec, status, has_ts=True) == []


def test_plan_finishes_a_half_applied_conversion():
    # The documented failure mode: hypertable created, compression policy
    # failed (or an operator interrupted). Re-running must add only the
    # missing compression, not repeat the rewrite/hypertable steps.
    spec = market_store.TABLES_BY_NAME["raw.kalshi_candle"]
    status = TableStatus(
        spec.table,
        exists=True,
        time_type="bigint",
        hypertable=True,
        compression_enabled=False,
        has_composite_index=True,
    )

    steps = market_store._plan(spec, status, has_ts=True)

    assert len(steps) == 1
    assert "enable compression" in steps[0]


def test_format_status_reports_a_compressed_hypertable_and_a_missing_table():
    rows = [
        TableStatus(
            "raw.kalshi_candle",
            exists=True,
            time_type="bigint",
            hypertable=True,
            compression_enabled=True,
            compressed_chunks=3,
            total_chunks=4,
            approx_rows=217_000_000,
            size="43 GB",
            has_composite_index=True,
        ),
        TableStatus("raw.polymarket_price", exists=False),
    ]

    text = market_store.format_status(rows, has_extension=True)

    lines = text.splitlines()
    assert lines[0] == "TimescaleDB extension: installed"
    assert lines[1] == (
        "raw.kalshi_candle: hypertable, bigint, compression on (3/4 chunks), "
        "composite index, ~217,000,000 rows, 43 GB"
    )
    assert lines[2] == "raw.polymarket_price: missing (run `mlb bootstrap`)"


def test_format_status_names_plain_postgres_explicitly():
    rows = [TableStatus("raw.kalshi_candle", exists=True, time_type="text")]

    text = market_store.format_status(rows, has_extension=False)

    assert text.splitlines()[0] == "TimescaleDB extension: not installed (plain PostgreSQL)"
    assert "plain table" in text
    assert "NO composite index" in text
    assert "unknown rows" in text
