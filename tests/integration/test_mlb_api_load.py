"""Real DB, real DataFrame/COPY loading — only the network (the `statsapi`
package's own HTTP calls) is mocked, returning small fixture payloads shaped
like real statsapi output.

bootstrap()'s real range is 1901-present (125+ seasons) for schedule/
standings/rosters/transactions, and 2026-present (per-game) for play-by-play
— far too slow and fixture-heavy to actually loop in a test, so every
FIRST_*_YEAR constant is monkeypatched down to a tiny window here. The loop
logic being exercised is identical either way."""

from datetime import date
from unittest.mock import patch

import pytest
import requests

from mlb_baseball import manifest
from mlb_baseball.connectors import mlb_api

TABLES = [
    "raw.mlb_schedule",
    "raw.mlb_standing",
    "raw.mlb_roster",
    "raw.mlb_transaction",
    "raw.mlb_playbyplay",
    "raw.mlb_live_game",
    "raw.mlb_venue",
    "raw.mlb_team_history",
    "raw.mlb_person",
    "raw.mlb_draft",
    "raw.mlb_boxscore_batting",
    "raw.mlb_boxscore_pitching",
    "raw.mlb_boxscore_fielding",
    "raw.mlb_umpire",
    "raw.mlb_win_prob",
    "raw.mlb_linescore",
    "raw.mlb_game_context",
    "raw.mlb_sport",
    "raw.mlb_league",
    "raw.mlb_division",
    "raw.mlb_season",
    "raw.mlb_player_pool",
    "raw.mlb_free_agent",
    "raw.mlb_coach",
    "raw.mlb_alumni",
    "raw.mlb_personnel",
    "raw.mlb_affiliate",
    "raw.mlb_attendance",
    "raw.mlb_game_pace",
    "raw.mlb_player_stat",
    "raw.mlb_team_stat",
    "raw.mlb_stat_leader",
    "raw.mlb_team_leader",
    "raw.mlb_award",
    "raw.mlb_conference",
    "raw.mlb_official_scorer",
    "raw.mlb_umpire_directory",
    "raw.mlb_datacaster",
    "raw.mlb_probable",
]


def _game(game_id, season, status="Final", **overrides):
    game = {
        "game_id": game_id,
        "game_datetime": f"{season}-04-01T18:05:00Z",
        "game_date": f"{season}-04-01",
        "game_type": "R",
        "status": status,
        "away_name": "New York Yankees",
        "home_name": "Baltimore Orioles",
        "away_id": 147,
        "home_id": 110,
        "away_score": 2,
        "home_score": 5,
        "national_broadcasts": ["MLBN"],
        "winning_pitcher": "Someone",
        "losing_pitcher": "Someone Else",
        "save_pitcher": None,
    }
    game.update(overrides)
    return game


FIXTURE_GAMES_BY_SEASON = {
    2024: [_game(2001, 2024), _game(2002, 2024)],
    2025: [_game(2003, 2025)],
    2026: [_game(2004, 2026), _game(2005, 2026), _game(2006, 2026)],
}

FIXTURE_STANDINGS_BY_SEASON = {
    2024: {201: {"div_name": "AL East", "teams": [{"name": "Orioles", "team_id": 110, "w": 1}]}},
    2025: {201: {"div_name": "AL East", "teams": [{"name": "Orioles", "team_id": 110, "w": 2}]}},
    2026: {201: {"div_name": "AL East", "teams": [{"name": "Orioles", "team_id": 110, "w": 3}]}},
}

FIXTURE_TEAMS = {"teams": [{"id": 110}]}
FIXTURE_ROSTER = {
    "roster": [
        {
            "person": {"id": 1, "fullName": "Player One"},
            "jerseyNumber": "10",
            "position": {"code": "1", "name": "Pitcher", "type": "Pitcher"},
            "status": {"code": "A", "description": "Active"},
        }
    ]
}
FIXTURE_TRANSACTIONS = {
    "transactions": [
        {
            "id": 1,
            "person": {"id": 1, "fullName": "Player One"},
            "toTeam": {"id": 110, "name": "Orioles"},
            "date": "2024-01-01",
            "typeCode": "SC",
            "typeDesc": "Status Change",
            "description": "Activated.",
        }
    ]
}
FIXTURE_PLAYBYPLAY = {
    "allPlays": [
        {
            "atBatIndex": 0,
            "about": {"inning": 1, "halfInning": "top"},
            "count": {"balls": 0, "strikes": 0, "outs": 1},
            "matchup": {
                "batter": {"id": 1, "fullName": "Player One"},
                "pitcher": {"id": 2, "fullName": "Player Two"},
            },
            "result": {"event": "Groundout", "eventType": "field_out", "description": "Groundout."},
        }
    ]
}

FIXTURE_VENUE_IDS = {"venues": [{"id": 100}]}
FIXTURE_VENUE_DETAIL = {
    "venues": [
        {
            "id": 100,
            "name": "Test Park",
            "active": True,
            "location": {"city": "Springfield"},
            "timeZone": {"id": "America/Chicago"},
            "fieldInfo": {"capacity": 5000},
        }
    ]
}
FIXTURE_TEAM_HISTORY = {
    "teams": [
        {
            "id": 110,
            "season": 1954,
            "name": "Baltimore Orioles",
            "venue": {"id": 100, "name": "Test Park"},
            "league": {"name": "American League"},
        }
    ]
}
FIXTURE_PEOPLE = {
    "people": [
        {
            "id": 1,
            "fullName": "Player One",
            "birthDate": "2000-01-01",
            "primaryPosition": {"code": "1", "name": "Pitcher"},
        }
    ]
}
FIXTURE_DRAFT = {
    "drafts": {
        "rounds": [
            {
                "picks": [
                    {
                        "pickRound": "1",
                        "pickNumber": 1,
                        "person": {"id": 1, "fullName": "Player One"},
                        "team": {"id": 110, "name": "Orioles"},
                        "home": {},
                        "school": {},
                    }
                ]
            }
        ]
    }
}
FIXTURE_BOXSCORE = {
    "teams": {
        "away": {
            "team": {"id": 147},
            "players": {
                "ID1": {
                    "person": {"id": 1, "fullName": "Player One"},
                    "position": {"code": "1", "name": "Pitcher"},
                    "status": {"code": "A"},
                    "stats": {"batting": {"atBats": 1}, "pitching": {}, "fielding": {"putOuts": 1}},
                }
            },
        },
        "home": {"team": {"id": 110}, "players": {}},
    },
    "officials": [{"official": {"id": 900, "fullName": "Ump One"}, "officialType": "Home Plate"}],
}
FIXTURE_WIN_PROB = [
    {
        "atBatIndex": 0,
        "about": {"inning": 1, "halfInning": "top"},
        "homeTeamWinProbability": 50.0,
        "awayTeamWinProbability": 50.0,
        "homeTeamWinProbabilityAdded": 0.0,
    }
]
FIXTURE_LINESCORE = {
    "innings": [
        {
            "num": 1,
            "home": {"runs": 0, "hits": 0, "errors": 0, "leftOnBase": 0},
            "away": {"runs": 1, "hits": 1, "errors": 0, "leftOnBase": 1},
        }
    ]
}
FIXTURE_CONTEXT_METRICS = {
    "game": {"gamePk": 1},
    "awayWinProbability": 53.6,
    "homeWinProbability": 46.4,
    "leftFieldSacFlyProbability": 0.5,
    "centerFieldSacFlyProbability": 0.6,
    "rightFieldSacFlyProbability": 0.7,
}

# ADR-020 reference/personnel/official-stats fixtures.
FIXTURE_SPORTS = {"sports": [{"id": 1, "code": "mlb", "name": "Major League Baseball"}]}
FIXTURE_LEAGUES = {"leagues": [{"id": 103, "name": "American League", "seasonDateInfo": {}}]}
FIXTURE_DIVISIONS = {"divisions": [{"id": 200, "name": "AL West", "league": {"id": 103}}]}
FIXTURE_SEASONS = {"seasons": [{"seasonId": "2024"}]}
FIXTURE_PLAYER_POOL = {"people": [{"id": 1, "fullName": "Player One", "currentTeam": {"id": 110}}]}
FIXTURE_FREE_AGENTS = {"freeAgents": [{"player": {"id": 1, "fullName": "Player One"}}]}
FIXTURE_COACHES = {"roster": [{"person": {"id": 2, "fullName": "Coach One"}, "job": "Manager"}]}
FIXTURE_ALUMNI = {"people": [{"id": 3, "fullName": "Alum One"}]}
FIXTURE_PERSONNEL = {"roster": [{"person": {"id": 4, "fullName": "Staffer One"}, "job": "GM"}]}
FIXTURE_AFFILIATES = {"teams": [{"id": 500, "name": "Farm Team", "league": {}, "sport": {}}]}
FIXTURE_ATTENDANCE = {"records": [{"year": "2024", "gamesTotal": 81}]}
FIXTURE_GAME_PACE = {"sports": [{"hitsPer9Inn": 16.0}]}
FIXTURE_STATS = {
    "stats": [
        {
            "splits": [
                {
                    "player": {"id": 1, "fullName": "Player One"},
                    "team": {"id": 110},
                    "stat": {"homeRuns": 30},
                }
            ]
        }
    ]
}
FIXTURE_TEAM_STATS = {
    "stats": [{"splits": [{"team": {"id": 110, "name": "Orioles"}, "stat": {"wins": 90}}]}]
}
FIXTURE_STAT_LEADERS = {
    "leagueLeaders": [
        {"leaders": [{"rank": 1, "value": "58", "person": {"id": 1, "fullName": "P"}}]}
    ]
}
FIXTURE_TEAM_LEADERS = {
    "teamLeaders": [{"leaders": [{"rank": 1, "value": "58", "person": {"id": 1, "fullName": "P"}}]}]
}
FIXTURE_AWARDS = {"awards": [{"id": "NLMVP", "name": "NL MVP"}]}
FIXTURE_CONFERENCES = {"conferences": [{"id": 301, "name": "PCL American Conference"}]}
FIXTURE_JOB_ROSTER = {
    "roster": [{"person": {"id": 5, "fullName": "Job Person"}, "job": "Scorer", "jobId": "SCOR"}]
}

# _load_probable's own schedule(hydrate=probablePitcher) call — a real,
# separate shape from FIXTURE_GAMES_BY_SEASON (which backs statsapi.schedule()
# itself, not statsapi.get("schedule", ...)). 5001's home side has an
# announced probable, away doesn't yet; 5002's away side has one, home
# doesn't — covers both directions of "not every side has one yet."
FIXTURE_PROBABLE_SCHEDULE = {
    "dates": [
        {
            "date": "2026-06-01",
            "games": [
                {
                    "gamePk": 5001,
                    "teams": {
                        "home": {"probablePitcher": {"id": 601, "fullName": "Home Probable"}},
                        "away": {},
                    },
                },
                {
                    "gamePk": 5002,
                    "teams": {
                        "home": {},
                        "away": {"probablePitcher": {"id": 602, "fullName": "Away Probable"}},
                    },
                },
            ],
        }
    ]
}


class _FixedDate(date):
    @classmethod
    def today(cls):
        return date(2026, 6, 1)


@pytest.fixture(autouse=True)
def _fixed_range(monkeypatch, tmp_path):
    monkeypatch.setattr(mlb_api, "date", _FixedDate)
    monkeypatch.setattr(mlb_api, "FIRST_SCHEDULE_YEAR", 2024)
    monkeypatch.setattr(mlb_api, "FIRST_STANDINGS_YEAR", 2024)
    monkeypatch.setattr(mlb_api, "FIRST_ROSTER_YEAR", 2024)
    monkeypatch.setattr(mlb_api, "FIRST_TRANSACTION_YEAR", 2024)
    monkeypatch.setattr(mlb_api, "FIRST_PLAYBYPLAY_YEAR", 2026)
    monkeypatch.setattr(mlb_api, "FIRST_DRAFT_YEAR", 2024)
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path / "downloads")
    monkeypatch.setattr(
        mlb_api,
        "_analytics_schedule",
        lambda season: FIXTURE_GAMES_BY_SEASON.get(season, []),
    )
    monkeypatch.setattr(
        mlb_api,
        "_fetch_analytics_document",
        lambda endpoint, _game_pk, params: _fake_get(endpoint, params=params),
    )


@pytest.fixture(autouse=True)
def _clean_tables(db_conn):
    def clear():
        db_conn.rollback()
        with db_conn.cursor() as cur:
            for table in TABLES:
                cur.execute(f"DROP TABLE IF EXISTS {table}")
            cur.execute("DELETE FROM meta.ingestion_item WHERE source = %s", (mlb_api.SOURCE,))
            cur.execute("DELETE FROM meta.ingestion_run WHERE source = %s", (mlb_api.SOURCE,))
        db_conn.commit()

    clear()
    yield
    # Same fix already applied to test_conform.py's own _clean_tables and
    # conftest.py's drop_tables_after: without this rollback, a test whose
    # own setup failed mid-transaction leaves db_conn in
    # InFailedSqlTransaction state, silently skipping every statement
    # below (including the DROP TABLEs) and leaving debris that poisons a
    # later, unrelated test run with a spurious "already exists" error.
    clear()


def _fake_get(endpoint, params=None, **kwargs):
    params = params or {}
    if endpoint == "schedule" and params.get("hydrate") == "linescore":
        return {
            "dates": [
                {
                    "games": [
                        {"gamePk": game["game_id"], "linescore": FIXTURE_LINESCORE}
                        for game in FIXTURE_GAMES_BY_SEASON.get(params["season"], [])
                    ]
                }
            ]
        }
    if endpoint == "teams":
        return FIXTURE_TEAMS
    if endpoint == "team_roster":
        return FIXTURE_ROSTER
    if endpoint == "transactions":
        return FIXTURE_TRANSACTIONS
    if endpoint == "game_playByPlay":
        return FIXTURE_PLAYBYPLAY
    if endpoint == "game_boxscore":
        return FIXTURE_BOXSCORE
    if endpoint == "game_winProbability":
        return FIXTURE_WIN_PROB
    if endpoint == "game_linescore":
        return FIXTURE_LINESCORE
    if endpoint == "game_contextMetrics":
        return FIXTURE_CONTEXT_METRICS
    if endpoint == "game":
        return FINAL_GAME_FEED
    if endpoint == "venue":
        return FIXTURE_VENUE_IDS if params.get("venueIds") == "" else FIXTURE_VENUE_DETAIL
    if endpoint == "teams_history":
        return FIXTURE_TEAM_HISTORY
    if endpoint == "people":
        return FIXTURE_PEOPLE
    if endpoint == "draft":
        return FIXTURE_DRAFT
    if endpoint == "sports":
        return FIXTURE_SPORTS
    if endpoint == "league":
        return FIXTURE_LEAGUES
    if endpoint == "divisions":
        return FIXTURE_DIVISIONS
    if endpoint == "seasons":
        return FIXTURE_SEASONS
    if endpoint == "sports_players":
        return FIXTURE_PLAYER_POOL
    if endpoint == "people_freeAgents":
        return FIXTURE_FREE_AGENTS
    if endpoint == "team_coaches":
        return FIXTURE_COACHES
    if endpoint == "team_alumni":
        return FIXTURE_ALUMNI
    if endpoint == "team_personnel":
        return FIXTURE_PERSONNEL
    if endpoint == "teams_affiliates":
        return FIXTURE_AFFILIATES
    if endpoint == "attendance":
        return FIXTURE_ATTENDANCE
    if endpoint == "gamePace":
        return FIXTURE_GAME_PACE
    if endpoint == "stats":
        return FIXTURE_STATS
    if endpoint == "teams_stats":
        return FIXTURE_TEAM_STATS
    if endpoint == "stats_leaders":
        return FIXTURE_STAT_LEADERS
    if endpoint == "team_leaders":
        return FIXTURE_TEAM_LEADERS
    if endpoint == "awards":
        return FIXTURE_AWARDS
    if endpoint == "conferences":
        return FIXTURE_CONFERENCES
    if endpoint in ("jobs_officialScorers", "jobs_umpires", "jobs_datacasters"):
        return FIXTURE_JOB_ROSTER
    if endpoint == "schedule":
        return FIXTURE_PROBABLE_SCHEDULE
    raise AssertionError(f"unexpected endpoint: {endpoint}")


def _mocked_statsapi():
    return patch.multiple(
        mlb_api.statsapi,
        schedule=lambda **kwargs: FIXTURE_GAMES_BY_SEASON.get(kwargs.get("season"), []),
        standings_data=lambda **kwargs: FIXTURE_STANDINGS_BY_SEASON.get(kwargs.get("season"), {}),
        get=_fake_get,
    )


def test_bootstrap_loads_full_history_across_multiple_seasons(db_conn):
    with _mocked_statsapi():
        counts = mlb_api.bootstrap()

    assert counts["raw.mlb_schedule"] == 6
    assert counts["raw.mlb_standing"] == 3
    assert counts["raw.mlb_roster"] == 3  # 1 player x 3 seasons (2024-2026)
    assert counts["raw.mlb_transaction"] == 3  # 1 transaction x 3 seasons
    assert (
        counts["raw.mlb_draft"] == 3
    )  # 1 pick x 3 seasons (2024-2026, FIRST_DRAFT_YEAR monkeypatched)
    assert counts["raw.mlb_playbyplay"] == 3  # 1 play x 3 completed 2026 games (all "Final")
    assert counts["raw.mlb_boxscore_batting"] == 3  # 1 batting-stat player x 3 games
    assert counts["raw.mlb_boxscore_fielding"] == 3
    assert counts["raw.mlb_umpire"] == 3  # 1 umpire x 3 games, 2026 game-detail only
    # win_prob/linescore/game_context cover all 6 games across all 3 seasons
    # (2024/2025 via the analytics-only range, 2026 via full game-detail) —
    # unlike playbyplay/boxscore/umpire, which stay 2026-only (see
    # FIRST_WIN_PROB_YEAR).
    assert counts["raw.mlb_win_prob"] == 6
    assert counts["raw.mlb_linescore"] == 12  # 1 inning x 2 sides x 6 games
    assert counts["raw.mlb_game_context"] == 6  # 1 row per game
    assert counts["raw.mlb_venue"] == 1
    assert counts["raw.mlb_team_history"] == 1
    assert counts["raw.mlb_person"] == 1
    # ADR-020 reference/personnel/official-stats data — season-scoped ones
    # (player_pool/free_agent/coach/alumni/game_pace/player_stat/team_stat/
    # stat_leader/team_leader) load once per season, same as schedule; the
    # whole-catalog/per-team-current ones (sport/league/division/season/
    # personnel/affiliate/attendance/award) load once, after the loop.
    assert counts["raw.mlb_player_pool"] == 3
    assert counts["raw.mlb_free_agent"] == 3
    assert counts["raw.mlb_coach"] == 3
    assert counts["raw.mlb_alumni"] == 6  # 1 team x 2 groups x 3 seasons
    assert counts["raw.mlb_game_pace"] == 3
    assert counts["raw.mlb_player_stat"] == 6  # 1 player x 2 groups x 3 seasons
    assert counts["raw.mlb_team_stat"] == 6
    # 10 LEADER_CATEGORIES x 1 leader row x 3 seasons.
    assert counts["raw.mlb_stat_leader"] == 30
    assert counts["raw.mlb_team_leader"] == 30
    assert counts["raw.mlb_sport"] == 1
    assert counts["raw.mlb_league"] == 1
    assert counts["raw.mlb_division"] == 1
    assert counts["raw.mlb_season"] == 1
    assert counts["raw.mlb_personnel"] == 1
    assert counts["raw.mlb_affiliate"] == 1
    assert counts["raw.mlb_attendance"] == 1
    assert counts["raw.mlb_award"] == 1
    assert counts["raw.mlb_conference"] == 1
    assert counts["raw.mlb_official_scorer"] == 1
    assert counts["raw.mlb_umpire_directory"] == 1
    assert counts["raw.mlb_datacaster"] == 1

    with db_conn.cursor() as cur:
        cur.execute("SELECT _season, count(*) FROM raw.mlb_schedule GROUP BY _season ORDER BY 1")
        assert cur.fetchall() == [("2024", 2), ("2025", 1), ("2026", 3)]
        cur.execute("SELECT _season, w FROM raw.mlb_standing ORDER BY _season")
        assert cur.fetchall() == [("2024", "1"), ("2025", "2"), ("2026", "3")]
        cur.execute("SELECT DISTINCT game_pk FROM raw.mlb_playbyplay ORDER BY 1")
        assert cur.fetchall() == [("2004",), ("2005",), ("2006",)]
        cur.execute("SELECT _season, count(*) FROM raw.mlb_win_prob GROUP BY _season ORDER BY 1")
        assert cur.fetchall() == [("2024", 2), ("2025", 1), ("2026", 3)]
        cur.execute("SELECT venue_id, city FROM raw.mlb_venue")
        assert cur.fetchall() == [("100", "Springfield")]
        cur.execute("SELECT person_id, full_name FROM raw.mlb_person")
        assert cur.fetchall() == [("1", "Player One")]


def test_bootstrap_is_idempotent_for_venue_team_history_person(db_conn):
    with _mocked_statsapi():
        mlb_api.bootstrap()
        mlb_api.bootstrap()

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_venue")
        assert cur.fetchone() == (1,)
        cur.execute("SELECT count(*) FROM raw.mlb_team_history")
        assert cur.fetchone() == (1,)
        cur.execute("SELECT count(*) FROM raw.mlb_person")
        assert cur.fetchone() == (1,)


def test_bootstrap_boxscore_and_umpires_replace_not_duplicate_per_game(db_conn):
    with _mocked_statsapi():
        mlb_api.bootstrap()
        mlb_api.bootstrap()

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_boxscore_batting WHERE game_pk = '2004'")
        assert cur.fetchone() == (1,)
        cur.execute("SELECT count(*) FROM raw.mlb_umpire WHERE game_pk = '2004'")
        assert cur.fetchone() == (1,)
        cur.execute("SELECT count(*) FROM raw.mlb_win_prob WHERE game_pk = '2004'")
        assert cur.fetchone() == (1,)


def test_bootstrap_skips_a_failing_season_and_continues(db_conn):
    def flaky_schedule(**kwargs):
        if kwargs.get("season") == 2025:
            raise RuntimeError("simulated transient API failure")
        return FIXTURE_GAMES_BY_SEASON.get(kwargs.get("season"), [])

    with (
        patch.object(mlb_api.statsapi, "schedule", side_effect=flaky_schedule),
        patch.object(mlb_api.statsapi, "standings_data", side_effect=lambda **k: {}),
        patch.object(mlb_api.statsapi, "get", side_effect=_fake_get),
    ):
        counts = mlb_api.bootstrap()

    # 2025's 1 game is missing, but 2024's 2 and 2026's 3 still landed.
    assert counts["raw.mlb_schedule"] == 5
    with db_conn.cursor() as cur:
        cur.execute("SELECT DISTINCT _season FROM raw.mlb_schedule ORDER BY 1")
        assert cur.fetchall() == [("2024",), ("2026",)]


def test_bootstrap_skips_a_failing_game_playbyplay_and_continues(db_conn):
    def flaky_get(endpoint, params=None, **kwargs):
        params = params or {}
        if endpoint == "game_playByPlay" and params.get("gamePk") == 2005:
            raise RuntimeError("simulated transient API failure")
        return _fake_get(endpoint, params, **kwargs)

    with (
        patch.object(
            mlb_api.statsapi,
            "schedule",
            side_effect=lambda **kwargs: FIXTURE_GAMES_BY_SEASON.get(kwargs.get("season"), []),
        ),
        patch.object(mlb_api.statsapi, "standings_data", side_effect=lambda **k: {}),
        patch.object(mlb_api.statsapi, "get", side_effect=flaky_get),
    ):
        counts = mlb_api.bootstrap()

    # game 2005's play failed, but 2004's and 2006's still landed.
    assert counts["raw.mlb_playbyplay"] == 2
    with db_conn.cursor() as cur:
        cur.execute("SELECT DISTINCT game_pk FROM raw.mlb_playbyplay ORDER BY 1")
        assert cur.fetchall() == [("2004",), ("2006",)]


def test_update_reloads_current_season_only_and_replaces_not_duplicates(db_conn):
    with _mocked_statsapi():
        mlb_api.bootstrap()
        mlb_api.update()

    with db_conn.cursor() as cur:
        cur.execute("SELECT _season, count(*) FROM raw.mlb_schedule GROUP BY _season ORDER BY 1")
        # Only 2026 (the "current" season under _FixedDate) gets touched again.
        assert cur.fetchall() == [("2024", 2), ("2025", 1), ("2026", 3)]
        cur.execute("SELECT _season, count(*) FROM raw.mlb_roster GROUP BY _season ORDER BY 1")
        assert cur.fetchall() == [("2024", 1), ("2025", 1), ("2026", 1)]


def test_update_refreshes_playbyplay_for_todays_started_games_only(db_conn, monkeypatch):
    monkeypatch.setattr(mlb_api, "REPAIR_BATCH_UPDATE", 0)
    schedule_today = [
        _game(5001, 2026, status="Final"),
        _game(5002, 2026, status="Scheduled"),  # hasn't started — no plays yet
    ]

    def schedule_dispatch(**kwargs):
        if "date" in kwargs:
            return schedule_today
        return FIXTURE_GAMES_BY_SEASON.get(kwargs.get("season"), [])

    with (
        patch.object(mlb_api.statsapi, "schedule", side_effect=schedule_dispatch),
        patch.object(mlb_api.statsapi, "standings_data", side_effect=lambda **k: {}),
        patch.object(mlb_api.statsapi, "get", side_effect=_fake_get),
    ):
        counts = mlb_api.update()

    assert counts["raw.mlb_playbyplay"] > 0
    with db_conn.cursor() as cur:
        cur.execute("SELECT DISTINCT game_pk FROM raw.mlb_playbyplay ORDER BY 1")
        assert cur.fetchall() == [("5001",)]  # 5002 never started, correctly skipped


def _schedule_only_2026(db_conn):
    with (
        patch.object(
            mlb_api.statsapi,
            "schedule",
            side_effect=lambda **kwargs: FIXTURE_GAMES_BY_SEASON.get(kwargs.get("season"), []),
        ),
        patch.object(mlb_api.statsapi, "standings_data", side_effect=lambda **k: {}),
    ):
        with db_conn.cursor() as cur:
            mlb_api._load_schedule(db_conn, 2026)
            db_conn.commit()
            cur.execute("SELECT count(*) FROM raw.mlb_schedule WHERE _season = '2026'")
            return cur.fetchone()[0]


def test_backfill_repairs_finished_games_with_no_detail_and_is_repeatable(db_conn):
    assert _schedule_only_2026(db_conn) > 0
    with patch.object(mlb_api.statsapi, "get", side_effect=_fake_get):
        first = mlb_api.backfill_history()
        second = mlb_api.backfill_history()

    assert first["raw.mlb_playbyplay"] > 0
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_playbyplay")
        after_second = cur.fetchone()[0]
    assert after_second == first["raw.mlb_playbyplay"]
    assert (
        second["raw.mlb_playbyplay"] == first["raw.mlb_playbyplay"]
        or second["raw.mlb_playbyplay"] == 0
    )
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM raw.mlb_schedule s WHERE _season='2026' AND status='Final'"
            " AND NOT EXISTS (SELECT 1 FROM raw.mlb_playbyplay p WHERE p.game_pk = s.game_id)"
        )
        assert cur.fetchone()[0] == 0


def test_next_season_schedule_is_loaded_once_published_and_refreshed_at_most_daily(db_conn):
    published = {2027: [_game(9001, 2027, "Scheduled"), _game(9002, 2027, "Scheduled")]}
    with patch.object(
        mlb_api.statsapi,
        "schedule",
        side_effect=lambda **kwargs: published.get(kwargs.get("season"), []),
    ) as schedule:
        assert mlb_api._load_next_schedule(db_conn, 2026) == 2
        db_conn.commit()
        assert mlb_api._load_next_schedule(db_conn, 2026) == 0  # refreshed just now
        assert schedule.call_count == 1
        with db_conn.cursor() as cur:
            cur.execute("UPDATE raw.mlb_schedule SET _loaded_at = now() - interval '2 days'")
        db_conn.commit()
        assert mlb_api._load_next_schedule(db_conn, 2026) == 2
        assert schedule.call_count == 2
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_schedule WHERE _season = '2027'")
        assert cur.fetchone()[0] == 2


def test_next_season_not_yet_published_loads_nothing(db_conn):
    with patch.object(mlb_api.statsapi, "schedule", return_value=[]):
        assert mlb_api._load_next_schedule(db_conn, 2026) == 0


def test_repair_includes_completed_early_games(db_conn):
    with patch.object(
        mlb_api.statsapi,
        "schedule",
        side_effect=lambda **kwargs: (
            [_game(9101, 2026, "Completed Early")] if kwargs.get("season") == 2026 else []
        ),
    ):
        mlb_api._load_schedule(db_conn, 2026)
        db_conn.commit()
    assert mlb_api._final_games_missing_detail(db_conn, 2026, 20) == [9101]


def test_repair_on_an_empty_database_finds_nothing(db_conn):
    assert mlb_api._final_games_missing_detail(db_conn, 2026, 20) == []


def test_update_repairs_only_a_bounded_batch(db_conn, monkeypatch):
    assert _schedule_only_2026(db_conn) >= 2
    monkeypatch.setattr(mlb_api, "REPAIR_BATCH_UPDATE", 1)
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_schedule WHERE _season='2026' AND status='Final'")
        finals = cur.fetchone()[0]
    with patch.object(mlb_api.statsapi, "get", side_effect=_fake_get):
        mlb_api._repair_game_detail(db_conn, 2026, mlb_api.REPAIR_BATCH_UPDATE)
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(DISTINCT game_pk) FROM raw.mlb_playbyplay")
        assert cur.fetchone()[0] == 1 < finals


LIVE_GAME_FEED = {
    "gameData": {
        "status": {"abstractGameState": "Live", "detailedState": "In Progress"},
        "datetime": {"officialDate": "2026-06-01"},
        "teams": {"away": {"name": "Yankees"}, "home": {"name": "Orioles"}},
    },
    "liveData": {
        "linescore": {
            "currentInning": 5,
            "inningState": "Top",
            "teams": {
                "away": {"runs": 2, "hits": 4, "errors": 0},
                "home": {"runs": 1, "hits": 3, "errors": 1},
            },
            "offense": {"batter": {"id": 111, "fullName": "Batter One"}},
            "defense": {"pitcher": {"id": 222, "fullName": "Pitcher One"}},
            "balls": 1,
            "strikes": 2,
            "outs": 1,
        }
    },
}

FINAL_GAME_FEED = {
    "gameData": {"status": {"abstractGameState": "Final", "detailedState": "Final"}},
    "liveData": {"linescore": {}},
}


def test_capture_live_appends_snapshot_only_for_live_games(db_conn):
    schedule_today = [_game(3001, 2026), _game(3002, 2026)]

    def fake_get(endpoint, params, **kwargs):
        assert endpoint == "game"
        return LIVE_GAME_FEED if params["gamePk"] == 3001 else FINAL_GAME_FEED

    with (
        patch.object(mlb_api.statsapi, "schedule", return_value=schedule_today),
        patch.object(mlb_api.statsapi, "get", side_effect=fake_get),
    ):
        count = mlb_api.capture_live(db_conn)
    db_conn.commit()

    assert count == 1
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT game_pk, current_inning, balls, strikes, outs, batter_name, pitcher_name, "
            "captured_at "
            "FROM raw.mlb_live_game"
        )
        row = cur.fetchone()
    assert row[:-1] == ("3001", "5", "1", "2", "1", "Batter One", "Pitcher One")
    assert row[-1] is not None


def test_capture_live_still_creates_the_table_when_nothing_is_live(db_conn):
    # Regression: the table's existence must not depend on the coincidence
    # of update() happening to run while a game is live — otherwise
    # check_table_exists reports a false "never bootstrapped?" on every
    # ordinary no-game-live day, as it did on the first real production run.
    schedule_today = [_game(3003, 2026)]
    with (
        patch.object(mlb_api.statsapi, "schedule", return_value=schedule_today),
        patch.object(mlb_api.statsapi, "get", return_value=FINAL_GAME_FEED),
    ):
        count = mlb_api.capture_live(db_conn)
    db_conn.commit()

    assert count == 0
    with db_conn.cursor() as cur:
        cur.execute("SELECT to_regclass('raw.mlb_live_game')")
        assert cur.fetchone() == ("raw.mlb_live_game",)
        cur.execute("SELECT count(*) FROM raw.mlb_live_game")
        assert cur.fetchone() == (0,)


def test_capture_live_appends_across_calls_instead_of_replacing(db_conn):
    schedule_today = [_game(3004, 2026)]
    with (
        patch.object(mlb_api.statsapi, "schedule", return_value=schedule_today),
        patch.object(mlb_api.statsapi, "get", return_value=LIVE_GAME_FEED),
    ):
        mlb_api.capture_live(db_conn)  # snapshot 1: bottom of the 5th, so to speak
        mlb_api.capture_live(db_conn)  # snapshot 2: same game, captured again later
    db_conn.commit()

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_live_game WHERE game_pk = '3004'")
        assert cur.fetchone() == (2,)  # both snapshots kept, not overwritten


def test_load_probable_lands_person_ids_not_just_names(db_conn):
    with patch.object(mlb_api.statsapi, "get", return_value=FIXTURE_PROBABLE_SCHEDULE):
        count = mlb_api._load_probable(db_conn)
    db_conn.commit()

    assert count == 2
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT game_pk, side, pitcher_id, pitcher_name FROM raw.mlb_probable ORDER BY game_pk"
        )
        rows = cur.fetchall()
    assert rows == [
        ("5001", "home", "601", "Home Probable"),
        ("5002", "away", "602", "Away Probable"),
    ]


def test_load_probable_is_idempotent_when_nothing_changed(db_conn):
    # update() re-fetches the identical days-ahead window every 5 minutes --
    # re-running against an unchanged announcement must not duplicate it
    # (see _new_probable_rows).
    with patch.object(mlb_api.statsapi, "get", return_value=FIXTURE_PROBABLE_SCHEDULE):
        mlb_api._load_probable(db_conn)
        second_count = mlb_api._load_probable(db_conn)
    db_conn.commit()

    assert second_count == 0
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_probable")
        assert cur.fetchone() == (2,)


def test_load_probable_appends_a_new_snapshot_on_a_scratch(db_conn):
    # A real scratch: the same (game_pk, side) gets a different pitcher_id
    # on a later poll. History must be kept (both snapshots present), and
    # the newer one must be resolvable as "the latest" via _loaded_at.
    scratched_schedule = {
        "dates": [
            {
                "games": [
                    {
                        "gamePk": 5001,
                        "teams": {
                            "home": {"probablePitcher": {"id": 999, "fullName": "Replacement Guy"}},
                            "away": {},
                        },
                    }
                ]
            }
        ]
    }
    with patch.object(mlb_api.statsapi, "get", return_value=FIXTURE_PROBABLE_SCHEDULE):
        mlb_api._load_probable(db_conn)
    with patch.object(mlb_api.statsapi, "get", return_value=scratched_schedule):
        second_count = mlb_api._load_probable(db_conn)
    db_conn.commit()

    assert second_count == 1
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT pitcher_id FROM raw.mlb_probable WHERE game_pk = '5001' AND side = 'home' "
            "ORDER BY _loaded_at"
        )
        assert cur.fetchall() == [("601",), ("999",)]  # both kept -- original, then the scratch


def test_update_includes_all_counts(db_conn, monkeypatch):
    monkeypatch.setattr(mlb_api, "REPAIR_BATCH_UPDATE", 0)  # counts here are today's games only
    with _mocked_statsapi():
        counts = mlb_api.update()

    assert set(counts) == {
        "raw.mlb_schedule",
        "raw.mlb_standing",
        "raw.mlb_roster",
        "raw.mlb_transaction",
        "raw.mlb_draft",
        "raw.mlb_playbyplay",
        "raw.mlb_boxscore_batting",
        "raw.mlb_boxscore_pitching",
        "raw.mlb_boxscore_fielding",
        "raw.mlb_umpire",
        "raw.mlb_win_prob",
        "raw.mlb_linescore",
        "raw.mlb_game_context",
        "raw.mlb_live_game",
        "raw.mlb_probable",
    }
    assert counts["raw.mlb_schedule"] == 3
    assert counts["raw.mlb_standing"] == 1
    assert counts["raw.mlb_live_game"] == 0  # FINAL_GAME_FEED — nothing live today
    # update()'s schedule(date=...) call doesn't match FIXTURE_GAMES_BY_SEASON
    # (keyed by season, not date) — no started games today under this fixture.
    assert counts["raw.mlb_playbyplay"] == 0
    # FIXTURE_PROBABLE_SCHEDULE: one announced side per game, 2 games.
    assert counts["raw.mlb_probable"] == 2


def test_update_does_not_touch_reference_personnel_stat_data(db_conn):
    # ADR-020: update() (called every 5 minutes by cron) deliberately never
    # refreshes the reference/personnel/official-stats data — only
    # bootstrap() does. A regression here would mean cron starts making
    # ~30 teams' worth of extra API calls every 5 minutes for data that
    # never changes that fast.
    with _mocked_statsapi():
        mlb_api.bootstrap()
        mlb_api.update()

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_coach")
        bootstrap_only_count = cur.fetchone()[0]
    assert bootstrap_only_count > 0
    # A second update() must not add or duplicate rows here.
    with _mocked_statsapi():
        mlb_api.update()
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_coach")
        assert cur.fetchone()[0] == bootstrap_only_count


def test_update_loads_a_bio_for_a_roster_id_added_after_bootstrap(db_conn):
    # fresh-database-bootstrap 2.2: update() refreshes the current roster but
    # deliberately does not reload every bio, so a player who joins the roster
    # after the last bootstrap used to stay absent from raw.mlb_person until
    # the next full bootstrap. The targeted pass must close only that gap.
    with _mocked_statsapi():
        mlb_api.bootstrap()

    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO raw.mlb_roster (person_id, _season) VALUES (%s, %s)",
            ("99", "2026"),
        )
    db_conn.commit()

    requested: list[list[int]] = []

    def fake_get(endpoint, params=None, **kwargs):
        if endpoint == "people":
            ids = [int(value) for value in params["personIds"].split(",")]
            requested.append(ids)
            return {
                "people": [
                    {"id": person_id, "fullName": f"Player {person_id}", "active": True}
                    for person_id in ids
                ]
            }
        return _fake_get(endpoint, params, **kwargs)

    with patch.object(mlb_api, "_get", side_effect=fake_get):
        assert mlb_api._load_missing_person(db_conn) == 1

    assert requested == [[99]]
    with db_conn.cursor() as cur:
        cur.execute("SELECT full_name FROM raw.mlb_person WHERE person_id = '99'")
        assert cur.fetchone() == ("Player 99",)

    requested.clear()
    with patch.object(mlb_api, "_get", side_effect=fake_get):
        assert mlb_api._load_missing_person(db_conn) == 0

    assert requested == []  # nothing missing: no bio request at all


def test_bootstrap_is_idempotent_for_reference_personnel_stat_data(db_conn):
    with _mocked_statsapi():
        mlb_api.bootstrap()
        mlb_api.bootstrap()

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_sport")
        assert cur.fetchone() == (1,)
        cur.execute("SELECT count(*) FROM raw.mlb_attendance")
        assert cur.fetchone() == (1,)
        cur.execute("SELECT _season, count(*) FROM raw.mlb_player_pool GROUP BY _season ORDER BY 1")
        assert cur.fetchall() == [("2024", 1), ("2025", 1), ("2026", 1)]


def test_reference_season_loads_keep_every_team_and_stat_group(db_conn, monkeypatch):
    # These loaders replace one season at a time.  They must aggregate all
    # teams/groups first: loading each sub-request with the same season scope
    # would silently leave only the final sub-request's rows behind.
    monkeypatch.setattr(mlb_api, "_season_team_ids", lambda season: [110, 111])
    with patch.object(mlb_api.statsapi, "get", side_effect=_fake_get):
        coach_count = mlb_api._load_coaches(db_conn, 2024)
        alumni_count = mlb_api._load_alumni(db_conn, 2024)
        player_count = mlb_api._load_stats(db_conn, 2024)
        team_count = mlb_api._load_team_stats(db_conn, 2024)
        leader_count = mlb_api._load_team_leaders(db_conn, 2024)
    db_conn.commit()

    assert (coach_count, alumni_count, player_count, team_count, leader_count) == (2, 4, 2, 2, 20)
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(DISTINCT team_id) FROM raw.mlb_coach WHERE _season = '2024'")
        assert cur.fetchone() == (2,)
        cur.execute("SELECT count(DISTINCT team_id) FROM raw.mlb_alumni WHERE _season = '2024'")
        assert cur.fetchone() == (2,)
        cur.execute('SELECT array_agg(DISTINCT "group" ORDER BY "group") FROM raw.mlb_player_stat')
        assert cur.fetchone() == (["hitting", "pitching"],)
        cur.execute('SELECT array_agg(DISTINCT "group" ORDER BY "group") FROM raw.mlb_team_stat')
        assert cur.fetchone() == (["hitting", "pitching"],)
        cur.execute(
            "SELECT count(DISTINCT team_id) FROM raw.mlb_team_leader WHERE _season = '2024'"
        )
        assert cur.fetchone() == (2,)


def test_health_check_reports_healthy_with_zero_live_and_playbyplay_rows(db_conn):
    # check_table_exists (not check_table_has_rows) backs raw.mlb_live_game
    # and raw.mlb_playbyplay specifically because 0 rows there is a normal,
    # healthy state — nothing live/started right now isn't "never bootstrapped."
    with _mocked_statsapi():
        mlb_api.bootstrap()
        mlb_api.update()
    db_conn.commit()

    checks = mlb_api.health_check()

    live_check = next(c for c in checks if c.name == "raw.mlb_live_game")
    assert live_check.ok
    roster_check = next(c for c in checks if c.name == "raw.mlb_roster")
    assert roster_check.ok
    tx_check = next(c for c in checks if c.name == "raw.mlb_transaction")
    assert tx_check.ok
    probable_check = next(c for c in checks if c.name == "raw.mlb_probable")
    assert probable_check.ok


def test_health_check_flags_a_season_with_incomplete_win_prob_coverage(db_conn):
    # Real gap found in a later review: season_already_loaded only checks
    # "does at least one row exist," not "is this season actually
    # complete" — confirmed directly against production, four consecutive
    # seasons (2022-2025) sat at literal 0/thousands of games covered,
    # invisible until someone happened to check by hand. This wires the
    # generic check_partition_coverage helper (see test_health.py) to
    # mlb_api's own raw.mlb_schedule/raw.mlb_win_prob tables.
    with db_conn.cursor() as cur:
        cur.execute("CREATE TABLE raw.mlb_schedule (game_id text, _season text, status text)")
        cur.execute(
            "INSERT INTO raw.mlb_schedule VALUES "
            "('1', '2023', 'Final'), ('2', '2023', 'Final'), "
            "('3', '2023', 'Final'), ('4', '2023', 'Final')"
        )
        cur.execute("CREATE TABLE raw.mlb_win_prob (game_pk text, _season text)")
        # Only 1 of 4 games covered — well below the 50% threshold.
        cur.execute("INSERT INTO raw.mlb_win_prob VALUES ('1', '2023')")
    db_conn.commit()

    checks = mlb_api.health_check()

    check = next(c for c in checks if c.name == "mlb_win_prob season coverage")
    assert not check.ok
    assert "2023" in check.detail

    with db_conn.cursor() as cur:
        cur.execute("DROP TABLE raw.mlb_schedule, raw.mlb_win_prob")
    db_conn.commit()


def test_health_check_covers_linescore_and_game_context_independently(db_conn):
    # Same gap, the other two tables: win_prob having full coverage must
    # not mask linescore/game_context being incomplete — each of the three
    # analytics tables gets its own independent check (see health_check()'s
    # generated list), so a partial per-game failure in just one of them is
    # still visible.
    with db_conn.cursor() as cur:
        cur.execute("CREATE TABLE raw.mlb_schedule (game_id text, _season text, status text)")
        cur.execute(
            "INSERT INTO raw.mlb_schedule VALUES "
            "('1', '2023', 'Final'), ('2', '2023', 'Final'), "
            "('3', '2023', 'Final'), ('4', '2023', 'Final')"
        )
        cur.execute("CREATE TABLE raw.mlb_win_prob (game_pk text, _season text)")
        cur.execute("CREATE TABLE raw.mlb_linescore (game_pk text, _season text)")
        cur.execute("CREATE TABLE raw.mlb_game_context (game_pk text, _season text)")
        # win_prob: full coverage, all 4 games.
        cur.execute(
            "INSERT INTO raw.mlb_win_prob VALUES "
            "('1', '2023'), ('2', '2023'), ('3', '2023'), ('4', '2023')"
        )
        # linescore/game_context: only 1 of 4 — the exact partial-failure
        # shape a season stuck mid-load would produce.
        cur.execute("INSERT INTO raw.mlb_linescore VALUES ('1', '2023')")
        cur.execute("INSERT INTO raw.mlb_game_context VALUES ('1', '2023')")
    db_conn.commit()

    checks = {c.name: c for c in mlb_api.health_check()}

    assert checks["mlb_win_prob season coverage"].ok
    assert not checks["mlb_linescore season coverage"].ok
    assert not checks["mlb_game_context season coverage"].ok
    assert "2023" in checks["mlb_linescore season coverage"].detail
    assert "2023" in checks["mlb_game_context season coverage"].detail

    with db_conn.cursor() as cur:
        cur.execute(
            "DROP TABLE raw.mlb_schedule, raw.mlb_win_prob, raw.mlb_linescore, raw.mlb_game_context"
        )
    db_conn.commit()


def test_win_prob_only_range_is_idempotent_across_bootstrap_reruns(db_conn):
    # FIRST_WIN_PROB_YEAR (1950, not monkeypatched here since 2024/2025 both
    # already fall under it in this fixture's 2024-2026 window) covers
    # 2024/2025 for win_prob only — a second bootstrap() run must not
    # re-fetch (and re-insert) those already-loaded seasons.
    with _mocked_statsapi():
        mlb_api.bootstrap()
        mlb_api.bootstrap()

    with db_conn.cursor() as cur:
        cur.execute("SELECT _season, count(*) FROM raw.mlb_win_prob GROUP BY _season ORDER BY 1")
        assert cur.fetchall() == [("2024", 2), ("2025", 1), ("2026", 3)]


def test_win_prob_only_range_retries_a_season_left_partially_loaded(db_conn):
    # Real gap found in a later review: the skip check only ever looked at
    # raw.mlb_win_prob, even though each game independently loads win_prob/
    # linescore/game_context via three separate API calls (see
    # _load_analytics_for_game). A season where win_prob succeeded but
    # linescore/game_context failed for some reason would have looked
    # "already loaded" forever after, silently skipped on every future
    # bootstrap re-run with no way to self-heal. Simulates exactly that:
    # a first bootstrap lands all three tables normally, then
    # raw.mlb_linescore for 2024 is wiped out (standing in for "that half
    # of a real run failed") — a second bootstrap must notice and refill
    # it, not skip 2024 just because raw.mlb_win_prob still has rows.
    with _mocked_statsapi():
        mlb_api.bootstrap()

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw.mlb_linescore WHERE _season = '2024'")
    db_conn.commit()

    with _mocked_statsapi():
        mlb_api.bootstrap()

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_linescore WHERE _season = '2024'")
        (count,) = cur.fetchone()
    assert count > 0, "2024 should have been retried, not skipped, once linescore went missing"


def test_analytics_ledger_never_hides_lost_raw_rows(db_conn):
    # Item status is evidence of a successful prior load, not permission to
    # ignore later data loss.  Deleting a typed raw row must make that game
    # non-terminal on the next staged pass and rebuild it from its source.
    with _mocked_statsapi():
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw.mlb_game_context WHERE game_pk = '2001'")
    db_conn.commit()

    with _mocked_statsapi():
        counts = mlb_api._load_analytics_for_season(db_conn, 2024)

    assert counts["raw.mlb_game_context"] == 1
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_game_context WHERE game_pk = '2001'")
        assert cur.fetchone() == (1,)


def test_analytics_ledger_never_hides_a_tampered_artifact(db_conn):
    with _mocked_statsapi():
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    assert mlb_api._terminal_analytics_games(db_conn, 2024) == {2001, 2002}

    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT artifact_path FROM meta.ingestion_item
            WHERE source = %s AND dataset = 'win_probability' AND item_key = '2024:2001'
            """,
            (mlb_api.SOURCE,),
        )
        (artifact_path,) = cur.fetchone()
    (manifest.DOWNLOADS_ROOT / mlb_api.SOURCE / artifact_path).write_bytes(b"tampered")

    assert mlb_api._terminal_analytics_games(db_conn, 2024) == set()


def test_analytics_season_complete_requires_every_terminal_game_and_linescore_proof(db_conn):
    with _mocked_statsapi():
        mlb_api._load_schedule(db_conn, 2024)
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()

    assert mlb_api._analytics_season_complete(db_conn, 2024)

    with db_conn.cursor() as cur:
        cur.execute(
            "DELETE FROM meta.ingestion_item "
            "WHERE source = %s AND dataset = 'context_metrics' AND item_key = '2024:2001'",
            (mlb_api.SOURCE,),
        )
    db_conn.commit()

    assert not mlb_api._analytics_season_complete(db_conn, 2024)


def test_win_prob_only_range_skips_playbyplay_boxscore_umpire(db_conn):
    # The whole point of splitting win_prob out from game-detail: 2024/2025
    # must NOT get playbyplay/boxscore/umpire rows, only win_prob.
    with _mocked_statsapi():
        mlb_api.bootstrap()

    with db_conn.cursor() as cur:
        cur.execute("SELECT DISTINCT _season FROM raw.mlb_playbyplay")
        assert cur.fetchall() == [("2026",)]
        cur.execute(
            "SELECT count(*) FROM raw.mlb_boxscore_batting "
            "WHERE game_pk IN ('2001', '2002', '2003')"
        )
        assert cur.fetchone() == (0,)


def test_win_prob_for_season_skips_whole_season_on_schedule_fetch_failure(db_conn):
    # Regression: a season's own analytics schedule call failing must not
    # crash the entire multi-decade bootstrap loop — caught and skipped,
    # same as every other per-season failure mode in this connector.
    def flaky_schedule(season):
        if season == 2024:
            raise RuntimeError("simulated transient API failure")
        return FIXTURE_GAMES_BY_SEASON.get(season, [])

    with (
        patch.object(mlb_api, "_analytics_schedule", side_effect=flaky_schedule),
        patch.object(
            mlb_api.statsapi,
            "schedule",
            side_effect=lambda **kwargs: FIXTURE_GAMES_BY_SEASON.get(kwargs.get("season"), []),
        ),
        patch.object(mlb_api.statsapi, "standings_data", side_effect=lambda **k: {}),
        patch.object(mlb_api.statsapi, "get", side_effect=_fake_get),
    ):
        counts = mlb_api.bootstrap()

    # 2024's win_prob failed (schedule fetch itself raised), but 2025/2026 landed.
    assert counts["raw.mlb_win_prob"] == 4  # 1 (2025) + 3 (2026)
    with db_conn.cursor() as cur:
        cur.execute("SELECT DISTINCT _season FROM raw.mlb_win_prob ORDER BY 1")
        assert cur.fetchall() == [("2025",), ("2026",)]


def test_first_win_prob_year_boundary_matches_real_confirmed_coverage():
    # Confirmed via direct testing against the real API: gamePk-based
    # game_winProbability/game_playByPlay/game_boxscore return real,
    # populated data for a 1950 game, but 404/empty for 1949 and every
    # year checked back to 1901.
    assert mlb_api.FIRST_WIN_PROB_YEAR == 1950


def test_already_loaded_analytics_games_empty_before_any_data(db_conn):
    # A fresh database has no raw.mlb_game_context table at all yet --
    # must return an empty set, not raise.
    assert mlb_api._already_loaded_analytics_games(db_conn, 2024) == set()


def test_analytics_rerun_skips_already_loaded_games(db_conn):
    # Regression: a real full-history bootstrap (1950-2026, ~24,600
    # candidate games) had no skip check here at all -- every re-run,
    # including a plain retry after an interruption, redid the *entire*
    # per-game analytics sweep from scratch. Confirmed the fix directly:
    # after one real load, a second call for the same season must not
    # re-fetch any game already present.
    call_count = {"n": 0}

    def counting_get(endpoint, params=None, **kwargs):
        if endpoint == "game_winProbability":
            call_count["n"] += 1
        return _fake_get(endpoint, params=params, **kwargs)

    def counting_analytics_document(endpoint, game_pk, params):
        return counting_get(endpoint, params=params)

    def fake_schedule(**kwargs):
        return FIXTURE_GAMES_BY_SEASON.get(kwargs.get("season"), [])

    with (
        patch.object(mlb_api.statsapi, "schedule", side_effect=fake_schedule),
        patch.object(mlb_api.statsapi, "get", side_effect=counting_get),
        patch.object(mlb_api, "_fetch_analytics_document", side_effect=counting_analytics_document),
    ):
        first = mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    assert first["raw.mlb_win_prob"] == 2  # both 2024 fixture games (2001, 2002)
    calls_after_first_run = call_count["n"]
    assert calls_after_first_run == 2

    with (
        patch.object(mlb_api.statsapi, "schedule", side_effect=fake_schedule),
        patch.object(mlb_api.statsapi, "get", side_effect=counting_get),
        patch.object(mlb_api, "_fetch_analytics_document", side_effect=counting_analytics_document),
    ):
        second = mlb_api._load_analytics_for_season(db_conn, 2024)

    assert second["raw.mlb_win_prob"] == 0  # nothing new -- both games already loaded
    assert call_count["n"] == calls_after_first_run  # zero additional API calls
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT dataset, status, artifact_path, artifact_sha256, rows
            FROM meta.ingestion_item
            WHERE source = %s AND item_key IN ('2024:2001', '2024:2002')
            ORDER BY item_key, dataset
            """,
            (mlb_api.SOURCE,),
        )
        ledger = cur.fetchall()
    assert len(ledger) == 4
    assert all(
        status == "loaded" and path and checksum and rows >= 0
        for _, status, path, checksum, rows in ledger
    )
    artifact = manifest.DOWNLOADS_ROOT / "mlb_api" / ledger[0][2]
    assert artifact.exists()


def test_analytics_commits_healthy_games_when_one_game_has_a_transient_failure(db_conn):
    def flaky_document(endpoint, game_pk, params):
        if game_pk == 2001 and endpoint == "game_winProbability":
            raise requests.exceptions.ConnectionError("temporary DNS failure")
        return _fake_get(endpoint, params=params)

    with patch.object(mlb_api, "_fetch_analytics_document", side_effect=flaky_document):
        first = mlb_api._load_analytics_for_season(db_conn, 2024)

    # Game 2002 is durable immediately; only 2001's failed document remains
    # pending instead of throwing away the whole two-game fixture batch.
    assert first["raw.mlb_win_prob"] == 1
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT status FROM meta.ingestion_item
            WHERE source = %s AND dataset = 'win_probability' AND item_key = '2024:2001'
            """,
            (mlb_api.SOURCE,),
        )
        assert cur.fetchone() == ("failed",)
        cur.execute("SELECT count(*) FROM raw.mlb_win_prob WHERE game_pk = '2002'")
        assert cur.fetchone() == (1,)

    with patch.object(
        mlb_api,
        "_fetch_analytics_document",
        side_effect=lambda endpoint, _game_pk, params: _fake_get(endpoint, params=params),
    ):
        second = mlb_api._load_analytics_for_season(db_conn, 2024)

    assert second["raw.mlb_win_prob"] == 1
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT status FROM meta.ingestion_item "
            "WHERE source = %s AND dataset = 'win_probability' AND item_key = '2024:2001'",
            (mlb_api.SOURCE,),
        )
        assert cur.fetchone() == ("loaded",)


def test_analytics_deduplicates_repeated_schedule_game_ids(db_conn):
    repeated_schedule = [*FIXTURE_GAMES_BY_SEASON[2024], FIXTURE_GAMES_BY_SEASON[2024][0]]
    calls = {"win_probability": 0}

    def counting_document(endpoint, game_pk, params):
        if endpoint == "game_winProbability":
            calls["win_probability"] += 1
        return _fake_get(endpoint, params=params)

    with (
        patch.object(mlb_api.statsapi, "schedule", return_value=repeated_schedule),
        patch.object(mlb_api, "_fetch_analytics_document", side_effect=counting_document),
    ):
        mlb_api._load_analytics_for_season(db_conn, 2024)

    assert calls["win_probability"] == 2


def test_analytics_loads_a_seasons_linescores_with_one_hydrated_schedule_request(db_conn):
    calls: list[tuple[str, dict]] = []

    def recording_get(endpoint, params=None, **kwargs):
        calls.append((endpoint, params or {}))
        return _fake_get(endpoint, params=params, **kwargs)

    def recording_analytics_document(endpoint, game_pk, params):
        return recording_get(endpoint, params=params)

    with (
        patch.object(
            mlb_api.statsapi,
            "schedule",
            side_effect=lambda **kwargs: FIXTURE_GAMES_BY_SEASON.get(kwargs["season"], []),
        ),
        patch.object(mlb_api.statsapi, "get", side_effect=recording_get),
        patch.object(
            mlb_api, "_fetch_analytics_document", side_effect=recording_analytics_document
        ),
    ):
        counts = mlb_api._load_analytics_for_season(db_conn, 2024)

    assert counts["raw.mlb_linescore"] == 4  # 2 games x home/away in one inning
    assert sum(endpoint == "game_linescore" for endpoint, _ in calls) == 0
    assert (
        sum(
            endpoint == "schedule" and params.get("hydrate") == "linescore"
            for endpoint, params in calls
        )
        == 1
    )
    assert all(
        params.get("fields") == mlb_api.WIN_PROB_FIELDS
        for endpoint, params in calls
        if endpoint == "game_winProbability"
    )


def test_linescore_schedule_artifact_is_resumable_and_repairs_lost_rows(db_conn):
    hydrated_calls = {"count": 0}

    def recording_get(endpoint, params=None, **kwargs):
        if endpoint == "schedule" and (params or {}).get("hydrate") == "linescore":
            hydrated_calls["count"] += 1
        return _fake_get(endpoint, params=params, **kwargs)

    with (
        patch.object(
            mlb_api.statsapi,
            "schedule",
            side_effect=lambda **kwargs: FIXTURE_GAMES_BY_SEASON.get(kwargs["season"], []),
        ),
        patch.object(mlb_api.statsapi, "get", side_effect=recording_get),
    ):
        first = mlb_api._load_analytics_for_season(db_conn, 2024)

    assert first["raw.mlb_linescore"] == 4
    assert hydrated_calls["count"] == 1
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT artifact_path, artifact_sha256, rows
            FROM meta.ingestion_item
            WHERE source = %s AND dataset = 'linescore_schedule' AND item_key = '2024'
            """,
            (mlb_api.SOURCE,),
        )
        artifact_path, checksum, rows = cur.fetchone()
    assert rows == 4
    assert checksum
    assert (manifest.DOWNLOADS_ROOT / mlb_api.SOURCE / artifact_path).exists()

    with (
        patch.object(
            mlb_api.statsapi,
            "schedule",
            side_effect=lambda **kwargs: FIXTURE_GAMES_BY_SEASON.get(kwargs["season"], []),
        ),
        patch.object(mlb_api.statsapi, "get", side_effect=recording_get),
    ):
        second = mlb_api._load_analytics_for_season(db_conn, 2024)
    assert second["raw.mlb_linescore"] == 0
    assert hydrated_calls["count"] == 1

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw.mlb_linescore WHERE game_pk = '2001'")
    db_conn.commit()

    with (
        patch.object(
            mlb_api.statsapi,
            "schedule",
            side_effect=lambda **kwargs: FIXTURE_GAMES_BY_SEASON.get(kwargs["season"], []),
        ),
        patch.object(mlb_api.statsapi, "get", side_effect=recording_get),
    ):
        repaired = mlb_api._load_analytics_for_season(db_conn, 2024)
    assert repaired["raw.mlb_linescore"] == 4
    assert hydrated_calls["count"] == 2


def test_analytics_artifact_paths_do_not_overwrite_a_resumed_batch():
    def result(game_pk: int) -> dict:
        return {
            "game_pk": game_pk,
            "documents": {
                "win_probability": {
                    "http_status": 200,
                    "url": f"https://example.test/game/{game_pk}/winProbability",
                    "payload": [],
                },
                "context_metrics": {
                    "http_status": 200,
                    "url": f"https://example.test/game/{game_pk}/contextMetrics",
                    "payload": {},
                },
            },
        }

    first_path, _ = mlb_api._artifact_for_analytics_batch(2024, 1, [result(2001)])
    second_path, _ = mlb_api._artifact_for_analytics_batch(2024, 1, [result(2002)])

    assert first_path != second_path
    assert (manifest.DOWNLOADS_ROOT / mlb_api.SOURCE / first_path).exists()
    assert (manifest.DOWNLOADS_ROOT / mlb_api.SOURCE / second_path).exists()


def test_analytics_replay_rebuilds_raw_tables_without_network(db_conn):
    with _mocked_statsapi():
        mlb_api._load_schedule(db_conn, 2024)
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw.mlb_win_prob")
        cur.execute("DELETE FROM raw.mlb_game_context")
        cur.execute("DELETE FROM raw.mlb_linescore")
    db_conn.commit()

    with patch.object(mlb_api.statsapi, "get", side_effect=AssertionError("network must not run")):
        counts = mlb_api.replay_analytics(start_year=2024, end_year=2024)

    assert counts == {
        "raw.mlb_win_prob": 2,
        "raw.mlb_linescore": 4,
        "raw.mlb_game_context": 2,
    }


def _forget_ledger(db_conn) -> None:
    """Leave raw rows and saved files, drop the ledger: the production situation."""
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM meta.ingestion_item WHERE source = %s", (mlb_api.SOURCE,))
    db_conn.commit()


def _ledger_rows(db_conn) -> list[tuple]:
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT dataset, item_key, status, rows, artifact_path, artifact_sha256 "
            "FROM meta.ingestion_item WHERE source = %s ORDER BY dataset, item_key",
            (mlb_api.SOURCE,),
        )
        return cur.fetchall()


def test_seed_ledger_rebuilds_the_ledger_from_saved_files(db_conn):
    with _mocked_statsapi():
        mlb_api._load_schedule(db_conn, 2024)
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    original = _ledger_rows(db_conn)
    assert original
    _forget_ledger(db_conn)

    preview = mlb_api.seed_analytics_ledger(db_conn, dry_run=True)
    assert _ledger_rows(db_conn) == []
    assert preview["seeded"] == len(original)
    assert preview["mismatched"] == []

    mlb_api.seed_analytics_ledger(db_conn)
    assert _ledger_rows(db_conn) == original

    # The rebuilt ledger is enough for the network-free replay.
    with patch.object(mlb_api.statsapi, "get", side_effect=AssertionError("network must not run")):
        assert mlb_api.replay_analytics(start_year=2024, end_year=2024)["raw.mlb_win_prob"] == 2


def test_seed_ledger_skips_games_whose_raw_rows_disagree_with_the_file(db_conn):
    with _mocked_statsapi():
        mlb_api._load_schedule(db_conn, 2024)
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    _forget_ledger(db_conn)
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw.mlb_win_prob WHERE game_pk = '2001'")
    db_conn.commit()

    report = mlb_api.seed_analytics_ledger(db_conn)

    assert [m["game_pk"] for m in report["mismatched"]] == [2001]
    keys = {(dataset, key) for dataset, key, *_ in _ledger_rows(db_conn)}
    assert ("win_probability", "2024:2001") not in keys
    assert ("context_metrics", "2024:2001") in keys


def test_seed_ledger_refuses_a_file_that_does_not_match_the_manifest(db_conn):
    with _mocked_statsapi():
        mlb_api._load_schedule(db_conn, 2024)
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    _forget_ledger(db_conn)
    batch = next((manifest.DOWNLOADS_ROOT / mlb_api.SOURCE / "analytics" / "2024").glob("batch-*"))
    batch.write_bytes(batch.read_bytes() + b"x")

    with pytest.raises(RuntimeError, match="checksum mismatch"):
        mlb_api.seed_analytics_ledger(db_conn)
    assert _ledger_rows(db_conn) == []


def test_seed_ledger_restore_mode_lets_replay_refill_incomplete_raw(db_conn):
    with _mocked_statsapi():
        mlb_api._load_schedule(db_conn, 2024)
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    _forget_ledger(db_conn)
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw.mlb_win_prob WHERE game_pk = '2001'")
        cur.execute("DELETE FROM raw.mlb_linescore WHERE game_pk = '2002'")
    db_conn.commit()

    report = mlb_api.seed_analytics_ledger(db_conn, restore=True)

    assert report["mismatched"] == []
    assert report["restorable"] == 2  # the 2001 win-prob rows and the 2024 linescore season

    with patch.object(mlb_api.statsapi, "get", side_effect=AssertionError("network must not run")):
        counts = mlb_api.replay_analytics(start_year=2024, end_year=2024)
    assert counts["raw.mlb_win_prob"] == 2
    assert counts["raw.mlb_linescore"] == 4
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.mlb_win_prob WHERE game_pk = '2001'")
        assert cur.fetchone()[0] > 0


def test_seed_ledger_restore_mode_never_replaces_raw_that_has_more_rows(db_conn):
    with _mocked_statsapi():
        mlb_api._load_schedule(db_conn, 2024)
        mlb_api._load_analytics_for_season(db_conn, 2024)
    db_conn.commit()
    _forget_ledger(db_conn)
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO raw.mlb_win_prob (game_pk, at_bat_index, _season) "
            "VALUES ('2001', 99, '2024')"
        )
    db_conn.commit()

    report = mlb_api.seed_analytics_ledger(db_conn, restore=True)

    assert [m["game_pk"] for m in report["mismatched"]] == [2001]


@pytest.fixture
def reference_tables(db_conn):
    names = ["raw.test_ref_a", "raw.test_ref_b"]
    with db_conn.cursor() as cur:
        for name in names:
            cur.execute(f"DROP TABLE IF EXISTS {name}")
            cur.execute(f"CREATE TABLE {name} (_season text)")
    db_conn.commit()
    yield names
    with db_conn.cursor() as cur:
        for name in names:
            cur.execute(f"DROP TABLE IF EXISTS {name}")
    db_conn.commit()


def _fake_loader(name, calls, *, fail=False):
    def load(conn, season):
        calls.append((name, season))
        if fail:
            raise RuntimeError("simulated source failure")
        with conn.cursor() as cur:
            cur.execute(f"INSERT INTO {name} VALUES (%s)", (str(season),))
        return 1

    return load


def test_a_failing_reference_table_does_not_discard_the_others(
    db_conn, monkeypatch, reference_tables
):
    calls: list[tuple[str, int]] = []
    a, b = reference_tables
    monkeypatch.setattr(
        mlb_api,
        "_reference_loaders",
        lambda: ((a, _fake_loader(a, calls, fail=True)), (b, _fake_loader(b, calls))),
    )
    counts = {a: 0, b: 0}

    mlb_api._load_reference_season(db_conn, 2010, 2026, counts)

    assert counts == {a: 0, b: 1}
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM raw.test_ref_b")
        assert cur.fetchone() == (1,)


def test_a_rerun_fetches_only_the_tables_a_past_season_is_missing(
    db_conn, monkeypatch, reference_tables
):
    calls: list[tuple[str, int]] = []
    a, b = reference_tables
    with db_conn.cursor() as cur:
        cur.execute(f"INSERT INTO {a} VALUES ('2010')")
    db_conn.commit()
    monkeypatch.setattr(
        mlb_api,
        "_reference_loaders",
        lambda: ((a, _fake_loader(a, calls)), (b, _fake_loader(b, calls))),
    )

    mlb_api._load_reference_season(db_conn, 2010, 2026, {a: 0, b: 0})

    assert calls == [(b, 2010)]


def test_the_current_season_is_always_refetched(db_conn, monkeypatch, reference_tables):
    calls: list[tuple[str, int]] = []
    a, _ = reference_tables
    with db_conn.cursor() as cur:
        cur.execute(f"INSERT INTO {a} VALUES ('2026')")
    db_conn.commit()
    monkeypatch.setattr(mlb_api, "_reference_loaders", lambda: ((a, _fake_loader(a, calls)),))

    mlb_api._load_reference_season(db_conn, 2026, 2026, {a: 0})

    assert calls == [(a, 2026)]


def _hydrated(*games):
    return {"dates": [{"games": list(games)}]}


def _hydrated_game(pk, innings, state="Final"):
    return {
        "gamePk": pk,
        "status": {"abstractGameState": state},
        "linescore": {"innings": innings},
    }


def test_finished_games_with_no_innings_are_found():
    data = _hydrated(
        _hydrated_game(1, [{"num": 1}]),
        _hydrated_game(2, []),
        _hydrated_game(3, [], state="Preview"),
        {"gamePk": 4, "status": {"abstractGameState": "Final"}},
    )

    assert mlb_api._games_without_linescore(data) == [2, 4]


def test_linescore_load_records_games_the_source_has_no_innings_for(db_conn, monkeypatch, tmp_path):
    monkeypatch.setattr(mlb_api.manifest, "DOWNLOADS_ROOT", tmp_path)
    data = _hydrated(_hydrated_game(11, []), _hydrated_game(12, []))

    mlb_api._load_linescores_for_season(db_conn, 2010, data=data)
    db_conn.commit()

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT item_key, status FROM meta.ingestion_item "
            "WHERE source = 'mlb_api' AND dataset = 'linescore' ORDER BY 1"
        )
        assert cur.fetchall() == [("2010:11", "unavailable"), ("2010:12", "unavailable")]
        cur.execute("DELETE FROM meta.ingestion_item WHERE source = 'mlb_api'")
    db_conn.commit()


def test_a_season_loaded_by_an_older_linescore_parser_is_reloaded(db_conn, monkeypatch, tmp_path):
    monkeypatch.setattr(mlb_api.manifest, "DOWNLOADS_ROOT", tmp_path)
    mlb_api._load_linescores_for_season(db_conn, 2011, data=_hydrated(_hydrated_game(21, [])))
    db_conn.commit()
    assert mlb_api._linescores_already_landed(db_conn, 2011)

    with db_conn.cursor() as cur:
        cur.execute(
            "UPDATE meta.ingestion_item SET parser_version = 'mlb-api-analytics-v3' "
            "WHERE source = 'mlb_api' AND dataset = 'linescore_schedule'"
        )
    db_conn.commit()

    assert not mlb_api._linescores_already_landed(db_conn, 2011)
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM meta.ingestion_item WHERE source = 'mlb_api'")
    db_conn.commit()
