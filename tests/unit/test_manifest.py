from datetime import UTC, datetime
from unittest.mock import Mock, patch

import pytest

from mlb_baseball import manifest


def test_download_writes_file_and_records_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=200, content=b"hello world")
    with patch.object(manifest, "get_with_retry", return_value=fake_response) as mock_get:
        dest = manifest.download("retrosheet", "2025csvs.zip", "https://example.com/2025csvs.zip")

    assert dest == tmp_path / "retrosheet" / "2025csvs.zip"
    assert dest.read_bytes() == b"hello world"
    mock_get.assert_called_once_with("https://example.com/2025csvs.zip")

    entry = manifest.load_manifest("retrosheet")["2025csvs.zip"]
    assert entry["status"] == "downloaded"
    assert entry["bytes"] == 11
    assert entry["url"] == "https://example.com/2025csvs.zip"
    assert not list((tmp_path / "retrosheet").glob("*.tmp"))


def test_save_manifest_replaces_atomically(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)

    manifest.save_manifest("retrosheet", {"one": {"status": "downloaded"}})

    assert manifest.load_manifest("retrosheet") == {"one": {"status": "downloaded"}}
    assert not (tmp_path / "retrosheet" / "manifest.json.tmp").exists()


def test_persist_artifact_atomically_records_generated_json_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)

    path, entry = manifest.persist_artifact(
        "mlb_api",
        "analytics/1967/batch-00001.ndjson.gz",
        b"compressed-json",
        url="https://statsapi.mlb.com/api/v1/game/{gamePk}/winProbability",
        metadata={"parser_version": "test-v1", "records": 2},
    )

    assert path.read_bytes() == b"compressed-json"
    assert entry["parser_version"] == "test-v1"
    assert manifest.load_manifest("mlb_api")["analytics/1967/batch-00001.ndjson.gz"]["records"] == 2
    assert not list(path.parent.glob("*.tmp"))


def test_download_skips_network_when_hash_matches_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=200, content=b"same bytes")
    with patch.object(manifest, "get_with_retry", return_value=fake_response) as mock_get:
        manifest.download("retrosheet", "f.zip", "https://example.com/f.zip")
        mock_get.reset_mock()
        dest = manifest.download("retrosheet", "f.zip", "https://example.com/f.zip")

    assert dest.read_bytes() == b"same bytes"
    mock_get.assert_not_called()


def test_download_refetches_when_disk_file_was_modified_or_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=200, content=b"original")
    with patch.object(manifest, "get_with_retry", return_value=fake_response):
        dest = manifest.download("retrosheet", "f.zip", "https://example.com/f.zip")
    dest.unlink()

    with patch.object(manifest, "get_with_retry", return_value=fake_response) as mock_get:
        manifest.download("retrosheet", "f.zip", "https://example.com/f.zip")

    mock_get.assert_called_once()


def test_download_returns_none_on_404(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=404)
    with patch.object(manifest, "get_with_retry", return_value=fake_response):
        result = manifest.download("retrosheet", "2099csvs.zip", "https://example.com/2099csvs.zip")

    assert result is None
    assert manifest.load_manifest("retrosheet") == {}


def test_download_required_raises_clearly_on_404(tmp_path, monkeypatch):
    # A must-exist file (rosters.zip, tranDB.zip, ...) 404ing means the
    # source moved or broke — the failure must name the source and URL, not
    # surface later as a TypeError from ZipFile(None).
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=404)
    with patch.object(manifest, "get_with_retry", return_value=fake_response):
        with pytest.raises(RuntimeError, match=r"rosters\.zip.*404.*example\.com"):
            manifest.download_required(
                "retrosheet_roster", "rosters.zip", "https://example.com/rosters.zip"
            )


def test_download_required_returns_path_on_success(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=200, content=b"zip bytes")
    with patch.object(manifest, "get_with_retry", return_value=fake_response):
        dest = manifest.download_required(
            "retrosheet_roster", "rosters.zip", "https://example.com/rosters.zip"
        )

    assert dest == tmp_path / "retrosheet_roster" / "rosters.zip"
    assert dest.read_bytes() == b"zip bytes"


def test_download_force_refetches_even_when_hash_matches_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=200, content=b"same bytes")
    with patch.object(manifest, "get_with_retry", return_value=fake_response) as mock_get:
        manifest.download("retrosheet_event", "2020seve.zip", "https://example.com/2020seve.zip")
        mock_get.reset_mock()
        manifest.download(
            "retrosheet_event", "2020seve.zip", "https://example.com/2020seve.zip", force=True
        )

    mock_get.assert_called_once()


def test_mark_status_updates_existing_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=200, content=b"data")
    with patch.object(manifest, "get_with_retry", return_value=fake_response):
        manifest.download("retrosheet", "f.zip", "https://example.com/f.zip")

    manifest.mark_status("retrosheet", "f.zip", "loaded")

    assert manifest.load_manifest("retrosheet")["f.zip"]["status"] == "loaded"


def test_mark_status_creates_entry_when_none_exists(tmp_path, monkeypatch):
    # Regression: mark_status used to silently no-op if the filename wasn't
    # already a manifest key (e.g. download() was mocked/bypassed rather
    # than actually called first) — it must always take effect.
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)

    manifest.mark_status("retrosheet", "never_downloaded.zip", "loaded")

    assert manifest.load_manifest("retrosheet")["never_downloaded.zip"]["status"] == "loaded"


def test_mark_status_records_optional_parser_and_schema_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    manifest.mark_status(
        "retrosheet", "f.zip", "parsed", parser_version="v2", schema_columns=["a", "b"]
    )
    entry = manifest.load_manifest("retrosheet")["f.zip"]
    assert entry["parser_version"] == "v2"
    assert entry["schema_fingerprint"] == manifest.schema_fingerprint(["a", "b"])


def test_load_manifest_returns_empty_dict_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)

    assert manifest.load_manifest("nonexistent_source") == {}


def test_check_downloads_directory_ok_when_writable_with_space(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path / "downloads")

    ok, detail = manifest.check_downloads_directory()

    assert ok
    assert "writable" in detail
    assert not (tmp_path / "downloads" / ".doctor_write_probe").exists()  # probe cleaned up


def test_check_downloads_directory_fails_when_not_writable(tmp_path, monkeypatch):
    readonly_dir = tmp_path / "readonly"
    readonly_dir.mkdir(mode=0o500)
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", readonly_dir / "downloads")

    try:
        ok, detail = manifest.check_downloads_directory()
    finally:
        readonly_dir.chmod(0o700)  # restore so tmp_path cleanup can remove it

    assert not ok
    assert "not writable" in detail


def test_check_downloads_directory_warns_below_disk_threshold(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    monkeypatch.setattr(manifest, "LOW_DISK_WARNING_BYTES", float("inf"))

    ok, detail = manifest.check_downloads_directory()

    assert not ok
    assert "GB free" in detail


def test_supersede_moves_cached_files_and_manifest_aside_without_deleting(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    fake_response = Mock(status_code=200, content=b"old bytes")
    with patch.object(manifest, "get_with_retry", return_value=fake_response):
        manifest.download("retrosheet_event", "1910seve.zip", "https://example.com/1910seve.zip")

    moved = manifest.supersede("retrosheet_event")

    assert moved is not None and moved.parent == tmp_path / "retrosheet_event" / "_superseded"
    assert (moved / "1910seve.zip").read_bytes() == b"old bytes"
    assert (moved / "manifest.json").exists()
    assert not (tmp_path / "retrosheet_event" / "1910seve.zip").exists()
    assert manifest.load_manifest("retrosheet_event") == {}


def test_after_supersede_download_fetches_the_new_file_and_load_status_resets(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    with patch.object(
        manifest, "get_with_retry", return_value=Mock(status_code=200, content=b"old")
    ):
        manifest.download("src", "a.zip", "https://example.com/a.zip")
    manifest.mark_status("src", "a.zip", "loaded")
    manifest.supersede("src")

    with patch.object(
        manifest, "get_with_retry", return_value=Mock(status_code=200, content=b"new")
    ) as get:
        dest = manifest.download("src", "a.zip", "https://example.com/a.zip")

    get.assert_called_once()
    assert dest is not None and dest.read_bytes() == b"new"
    assert manifest.load_manifest("src")["a.zip"]["status"] == "downloaded"


def test_supersede_with_nothing_cached_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)

    assert manifest.supersede("never_downloaded") is None
    assert not (tmp_path / "never_downloaded").exists()


def test_supersede_twice_in_the_same_second_does_not_collide(tmp_path, monkeypatch):
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    frozen = datetime(2026, 10, 2, 12, 0, 0, tzinfo=UTC)

    class _Clock:
        @staticmethod
        def now(tz=None):
            return frozen

    monkeypatch.setattr(manifest, "datetime", _Clock)
    for round_number in (1, 2):
        source_dir = tmp_path / "src"
        source_dir.mkdir(exist_ok=True)
        (source_dir / "a.zip").write_bytes(b"x")
        manifest.save_manifest("src", {"a.zip": {"status": "loaded"}})
        moved = manifest.supersede("src")
        assert moved is not None
        assert (moved / "a.zip").exists(), round_number

    kept = sorted(p.name for p in (tmp_path / "src" / "_superseded").iterdir())
    assert kept == ["20261002T120000Z", "20261002T120000Z-1"]


def test_load_marker_is_scoped_to_the_database_that_wrote_it(tmp_path, monkeypatch):
    """One download directory serves every database on the machine, so a bare
    "loaded" flag said nothing about which one (2026-11-08: a second database
    bootstrapped "successfully" with 0 rows in under a second)."""
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql:///mlb_rehearsal")

    manifest.mark_status("retrosheet_event", "2020seve.zip", "loaded")

    entry = manifest.load_manifest("retrosheet_event")["2020seve.zip"]
    assert entry["loaded_database"] == "mlb_rehearsal"
    assert manifest.loaded_here(entry)

    monkeypatch.setenv("DATABASE_URL", "postgresql:///some_other_database")
    assert not manifest.loaded_here(entry)


def test_load_marker_written_before_database_was_recorded_is_not_trusted(monkeypatch):
    # Existing manifests carry only status="loaded". Treating that as "already
    # in this database" is exactly the silent-empty-bootstrap bug, so an
    # unlabelled marker must force a reload (the downloaded file is reused).
    monkeypatch.setenv("DATABASE_URL", "postgresql:///mlb_rehearsal")

    assert not manifest.loaded_here({"status": "loaded"})
    assert not manifest.loaded_here({"status": "downloaded"})
    assert not manifest.loaded_here({})


def test_load_marker_without_a_configured_database_is_never_trusted(tmp_path, monkeypatch):
    # A download-only command with no DATABASE_URL must not claim a load.
    monkeypatch.setattr(manifest, "DOWNLOADS_ROOT", tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    manifest.mark_status("retrosheet", "rosters.zip", "loaded")

    entry = manifest.load_manifest("retrosheet")["rosters.zip"]
    assert entry["loaded_database"] == ""
    assert not manifest.loaded_here(entry)
