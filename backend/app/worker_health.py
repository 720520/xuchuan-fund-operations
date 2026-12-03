"""Container readiness check backed by the worker's existing shared heartbeat."""
import json
from datetime import datetime, timezone

from .config import Settings
from .processing_progress import STALE_SECONDS, progress_directory


def healthy(settings, at=None):
    at = at or datetime.now(timezone.utc)
    try:
        paths = list(progress_directory(settings).glob("*.json"))
        if not paths:
            return False
        latest = max(paths, key=lambda path: path.stat().st_mtime_ns)
        state = json.loads(latest.read_text(encoding="utf-8"))
        age = (at - datetime.fromisoformat(state["updated_at"])).total_seconds()
        return state["state"] in {"idle", "running"} and 0 <= age <= STALE_SECONDS
    except (OSError, ValueError, KeyError, TypeError):
        return False


if __name__ == "__main__":
    raise SystemExit(0 if healthy(Settings()) else 1)
