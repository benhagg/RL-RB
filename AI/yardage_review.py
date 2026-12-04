"""Review suspicious yardage asynchronously using captured ball positions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import threading

MIN_YARDS = -5.0
RESULT_TIMEOUT_MS = 8000
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="yardage-review")
_lock = threading.Lock()


def suspicious(yards):
    return isinstance(yards, (int, float)) and not isinstance(yards, bool) and math.isfinite(yards) and yards < MIN_YARDS


def submit_review(path: Path, result, evidence):
    _executor.submit(_review, Path(path), result.copy(), evidence.copy())


def _review(path, result, evidence):
    start_x, end_x, direction = evidence.get("start_ball_x"), evidence.get("dead_ball_x"), evidence.get("drive_direction")
    estimate = None
    if all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
           for x in (start_x, end_x, direction)) and direction in (-1, 1):
        estimate = (end_x - start_x) * direction / 20.0
    difference = estimate - result["reported_yards_gained"] if estimate is not None else None
    assessment = ("insufficient_evidence" if difference is None else
                  "possible_mismatch" if abs(difference) > 2 else "roughly_consistent")
    review = {"play_id": result["play_id"], "reviewed_at": datetime.now(timezone.utc).isoformat(),
              "reported_yards": result["reported_yards_gained"], "evidence": evidence,
              "estimated_ball_movement_yards": estimate, "difference_from_reported": difference,
              "assessment": assessment,
              "status": "needs_review", "note": "Ball movement is approximate and does not establish the official spot."}
    with _lock:
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(review, separators=(",", ":"), allow_nan=False) + "\n")
