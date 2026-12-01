import json
from datetime import datetime, timedelta, timezone

from app.calendar_refresh import refresh_official_sources, read_status
from app.config import Settings
from app.processing_progress import progress_directory
from app.worker_health import healthy


def test_calendar_cache_stays_in_writable_archive(tmp_path):
    settings = Settings(storage=tmp_path / "archive")
    settings.storage.mkdir()

    def offline(*args, **kwargs):
        raise OSError("test network unavailable")

    tmp_path.chmod(0o500)
    try:
        result = refresh_official_sources(settings, opener=offline)
        assert result["status"] == "unavailable"
        assert (settings.storage / ".calendar-source-check.json").is_file()
        assert read_status(settings) == result
    finally:
        tmp_path.chmod(0o700)


def test_worker_health_rejects_missing_error_and_stale_heartbeats(tmp_path):
    settings = Settings(storage=tmp_path / "archive")
    at = datetime.now(timezone.utc)
    assert not healthy(settings, at)
    directory = progress_directory(settings)
    directory.mkdir(parents=True)
    path = directory / "worker.json"
    for state, age, expected in [("running", 5, True), ("idle", 10, True),
                                 ("error", 0, False), ("running", 46, False),
                                 ("running", -1, False)]:
        path.write_text(json.dumps({"state": state, "updated_at": (at - timedelta(seconds=age)).isoformat()}))
        assert healthy(settings, at) is expected
    path.write_text("incomplete-json")
    assert not healthy(settings, at)
