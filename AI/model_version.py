"""Identify model versions in recorded play outcomes."""
from datetime import datetime, timezone

# User-supplied cutoff: 10:15 p.m. MST on December 3, 2026.
CUTOFF = datetime(2026, 12, 4, 5, 15, tzinfo=timezone.utc)


def model_for_play(play):
    if "model_version" in play:
        value = play["model_version"]
        return value if value in ("v2", "v3") else None
    try:
        recorded = datetime.fromisoformat(play["recorded_at"].replace("Z", "+00:00"))
        if recorded.tzinfo is None:
            return None
        return "v2" if recorded.astimezone(timezone.utc) < CUTOFF else "v3"
    except (KeyError, AttributeError, ValueError, TypeError):
        return None
