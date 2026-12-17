"""Dispatch coverage for `mlb setup` and `mlb market-store`.

Both commands are new orchestration surfaces over existing modules, so the
argument parser and the exact call each handler makes are the thing worth
testing here; the modules themselves have their own tests.
"""

from unittest.mock import MagicMock

import pytest

from mlb_baseball import cli
from mlb_baseball.health import Check
from mlb_baseball.market_store import TableStatus


def test_market_store_status_is_read_only_and_passes_the_selected_tables(monkeypatch, capsys):
    from mlb_baseball import market_store

    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.cursor.return_value.__enter__.return_value = MagicMock()
    monkeypatch.setattr("mlb_baseball.db.get_connection", lambda: conn)

    seen = {}
    rows = [TableStatus("raw.kalshi_candle", False)]
    monkeypatch.setattr(market_store, "extension_installed", lambda cur: False)
    monkeypatch.setattr(
        market_store,
        "status",
        lambda conn_arg, tables: (seen.update(conn=conn_arg, tables=tables), rows)[1],
    )
    monkeypatch.setattr(
        market_store,
        "format_status",
        lambda format_rows, has_extension: f"format:{has_extension}:{len(format_rows)}",
    )

    cli.main(["market-store", "status", "--table", "raw.kalshi_candle"])

    assert seen == {"conn": conn, "tables": ["raw.kalshi_candle"]}
    assert "format:False:1" in capsys.readouterr().out


def test_market_store_enable_dry_run_forwards_the_flag_and_prints_the_plan(monkeypatch, capsys):
    from mlb_baseball import market_store

    seen = {}

    def fake_enable(*, tables, dry_run):
        seen.update(tables=tables, dry_run=dry_run)
        return ["raw.kalshi_candle: create index"]

    monkeypatch.setattr(market_store, "enable", fake_enable)

    cli.main(["market-store", "enable", "--table", "raw.kalshi_candle", "--dry-run"])

    assert seen == {"tables": ["raw.kalshi_candle"], "dry_run": True}
    out = capsys.readouterr().out
    assert "raw.kalshi_candle: create index" in out
    assert "dry run only; nothing changed" in out


def test_market_store_unknown_table_is_a_parser_error(monkeypatch, capsys):
    from mlb_baseball import market_store

    def fake_enable(*, tables, dry_run):
        raise ValueError("unknown market table(s): raw.nope")

    monkeypatch.setattr(market_store, "enable", fake_enable)

    with pytest.raises(SystemExit) as exc:
        cli.main(["market-store", "enable", "--table", "raw.nope"])
    assert exc.value.code == 2
    assert "unknown market table" in capsys.readouterr().err


def test_setup_dry_run_stops_after_preflight_and_writes_nothing(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        "mlb_baseball.preflight.run",
        lambda settings, sources, with_conform: ([Check("database", True, "reachable")], []),
    )
    monkeypatch.setattr(cli.migrate, "main", lambda *a, **k: calls.append("migrate"))
    monkeypatch.setattr(cli, "_run_all", lambda *a, **k: calls.append("bootstrap") or False)
    monkeypatch.setattr(cli.conform, "run", lambda: calls.append("conform") or {})

    with pytest.raises(SystemExit) as exc:
        cli.main(["setup", "--dry-run"])

    assert exc.value.code == 0
    assert calls == []
    out = capsys.readouterr().out
    assert "[OK] database: reachable" in out
    assert "dry run only; nothing was migrated" in out


def test_setup_stops_before_bootstrap_when_preflight_fails(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        "mlb_baseball.preflight.run",
        lambda settings, sources, with_conform: ([Check("database", False, "unreachable")], []),
    )
    monkeypatch.setattr(cli, "_run_all", lambda *a, **k: calls.append("bootstrap") or False)

    with pytest.raises(SystemExit) as exc:
        cli.main(["setup"])

    assert exc.value.code == 1
    assert calls == []
    assert "preflight failed" in capsys.readouterr().out


def test_setup_stops_before_derived_rebuild_when_a_source_fails(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        "mlb_baseball.preflight.run",
        lambda settings, sources, with_conform: ([Check("database", True, "reachable")], []),
    )
    monkeypatch.setattr(cli.migrate, "main", lambda *a, **k: calls.append("migrate"))
    monkeypatch.setattr(cli, "_run_all", lambda *a, **k: calls.append("bootstrap") or True)
    monkeypatch.setattr(cli.conform, "run", lambda: calls.append("conform") or {})

    with pytest.raises(SystemExit) as exc:
        cli.main(["setup", "--with-derived"])

    assert exc.value.code == 1
    assert calls == ["migrate", "bootstrap"]
    out = capsys.readouterr().out
    assert "the raw layer is incomplete" in out
    assert "mlb ingest <source> --mode bootstrap" in out
