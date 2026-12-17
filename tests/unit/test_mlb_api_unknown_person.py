"""One person id the MLB API does not know must not stop the whole update."""

from unittest.mock import patch

import pytest
import requests

from mlb_baseball.connectors import mlb_api


def _api(unknown: str, status: int = 404):
    """The reply seen in production: 404 for a request naming the unknown id."""

    def get(endpoint, params, **kwargs):
        ids = params["personIds"].split(",")
        if unknown in ids:
            reply = requests.Response()
            reply.status_code = status
            raise requests.exceptions.HTTPError(f"{status} Client Error", response=reply)
        return {"people": [{"id": int(i), "fullName": f"P{i}"} for i in ids]}

    return get


def test_unknown_person_is_skipped_and_the_others_are_kept():
    with patch.object(mlb_api, "_get", side_effect=_api("116751")):
        with patch.object(mlb_api, "call_with_retry", lambda fn, *a, **k: fn(*a, **k)):
            df = mlb_api._person_df([1, 116751, 2, 3])

    assert sorted(df["person_id"]) == [1, 2, 3]


def test_only_unknown_person_gives_no_rows():
    with patch.object(mlb_api, "_get", side_effect=_api("116751")):
        with patch.object(mlb_api, "call_with_retry", lambda fn, *a, **k: fn(*a, **k)):
            assert mlb_api._person_df([116751]).empty


def test_other_errors_still_fail_the_run():
    with patch.object(mlb_api, "_get", side_effect=_api("1", status=500)):
        with patch.object(mlb_api, "call_with_retry", lambda fn, *a, **k: fn(*a, **k)):
            with pytest.raises(requests.exceptions.HTTPError):
                mlb_api._person_df([1])
