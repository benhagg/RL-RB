"""Build play summaries from live frames, including post-play state updates."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from uuid import uuid4

from reward import turnover_penalty_for, reward_from_play, yards_gained
from yardage_review import RESULT_TIMEOUT_MS, suspicious, submit_review


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class PlayTracker:
    def __init__(self, path: Path):
        self.path = path
        self.stream_id = uuid4().hex
        self.current = None
        self.previous_live = None

    def _write(self, status, reason=None, end=None):
        play = self.current
        if play is None:
            return
        start = play["start"]
        if start.get("down") == 99:
            status, reason = "incomplete", "down_99"
        result = {
            "play_id": play["id"], "stream_id": self.stream_id,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "status": status, "reason": reason, "start_t": play["start_t"],
            "start_confirmed": play["confirmed_start"],
            "dead_ball_t": play.get("dead_ball_t"), "result_t": end.get("t") if end else None,
            "start_distance_to_goal": start.get("distance_to_goal"),
            "end_distance_to_goal": None, "yards_gained": None, "touchdowns": None,
            "reward": None, "start_down": start.get("down"),
            "start_possession": start.get("possession"), "roster_snapshot": play.get("roster_snapshot"),
            "model_version": play.get("model_version"), "model_version_source": "controller" if play.get("model_version") else "unknown",
            "turnover": play.get("turnover"),
        }
        turnover_type = play.get("turnover", {}).get("type")
        if play.get("turnover") and turnover_type != "turnover_on_downs":
            penalty = turnover_penalty_for(turnover_type)
            result["turnover_penalty"] = -penalty
            result["reward_basis"] = "turnover_only"
            if status == "complete":
                result["reward"] = -penalty
        elif status == "complete" and end:
            state = end["state"]
            touchdowns = state["touchdowns"] - start["touchdowns"]
            final_distance = 0.0 if touchdowns else state["distance_to_goal"]
            result.update(end_distance_to_goal=final_distance,
                          yards_gained=yards_gained(start["distance_to_goal"], final_distance),
                          touchdowns=touchdowns,
                          reward=reward_from_play(start["distance_to_goal"], final_distance,
                                                  start["touchdowns"], state["touchdowns"]))
            if turnover_type == "turnover_on_downs":
                result["reward_basis"] = "yardage_minus_2_5"
                result["yardage_reference"] = "starting_offense"
        if suspicious(result.get("yards_gained")):
            result["reported_yards_gained"] = result["yards_gained"]
            result["status"] = "incomplete"
            result["reason"] = "yardage_below_minus_five"
            result["yards_gained"] = None
            result["reward"] = None
            submit_review(self.path.parent / "yardage_reviews.jsonl", result, {
                "start_ball_x": play.get("start_ball_x"),
                "dead_ball_x": play.get("dead_ball_x"),
                "drive_direction": start.get("drive_direction"),
                "start_distance_to_goal": start.get("distance_to_goal"),
                "reported_end_distance_to_goal": result.get("end_distance_to_goal"),
                "dead_ball_t": play.get("dead_ball_t"), "result_t": result.get("result_t"),
            })
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.current = None

    def observe(self, frame, recording, live, roster_snapshot=None):
        state = frame.get("game_state") if isinstance(frame, dict) else None
        state = state if isinstance(state, dict) else {}
        known_state = isinstance(state.get("ball_dead"), bool) and isinstance(state.get("running_play"), bool)
        if not recording:
            if self.current:
                self._write("incomplete", "recording_paused")
            self.previous_live = live if known_state else None
            return None

        current = self.current
        if current and current.get("dead_ball_seen"):
            start = current["start"]
            timestamp = frame.get("t")
            if number(timestamp) and number(current.get("dead_ball_t")) and timestamp - current["dead_ball_t"] > RESULT_TIMEOUT_MS:
                self._write("incomplete", "result_timed_out")
            elif state.get("possession") is not None and start.get("possession") is not None and state["possession"] != start["possession"]:
                if number(start.get("down")) and start["down"] == 4 and not current.get("turnover"):
                    current["turnover"] = {
                        "type": "turnover_on_downs", "t": frame.get("t"),
                        "classification": "inferred",
                    }
                if current.get("turnover", {}).get("type") == "turnover_on_downs":
                    distance = state.get("distance_to_goal")
                    if number(distance):
                        corrected = dict(state, distance_to_goal=100.0 - distance)
                        self._complete(corrected, timestamp)
                    else:
                        self._write("incomplete", "turnover_yardage_unavailable")
                elif current.get("turnover"):
                    self._write("complete", end={"t": frame.get("t"), "state": state})
                else:
                    self._write("incomplete", "possession_changed")
            elif number(state.get("snaps")) and number(start.get("snaps")) and state["snaps"] != start["snaps"]:
                self._complete(state, frame.get("t"))
            elif live:
                self._write("incomplete", "next_play_before_result")

        if live and self.current is None:
            self.current = {
                "id": uuid4().hex, "start": dict(state), "start_t": frame.get("t"),
                "model_version": frame.get("model_version") if frame.get("model_version") in ("v2", "v3") else None,
                "confirmed_start": self.previous_live is False,
                "roster_snapshot": roster_snapshot,
            }
        if self.current:
            entities = frame.get("entities") or []
            ball = next((entity for entity in entities if isinstance(entity, dict) and entity.get("role") == "BALL"), None)
            if ball and number(ball.get("x")):
                self.current.setdefault("start_ball_x", ball["x"])
                if state.get("ball_dead") is True:
                    self.current["dead_ball_x"] = ball["x"]
            self._observe_holder(frame, state)
        play_id = self.current["id"] if self.current else None
        if self.current and state.get("ball_dead") is True and not self.current.get("dead_ball_seen"):
            self.current["dead_ball_seen"] = True
            self.current["dead_ball_t"] = frame.get("t")
            start_td, end_td = self.current["start"].get("touchdowns"), state.get("touchdowns")
            if self.current.get("turnover"):
                self._write("complete", end={"t": frame.get("t"), "state": state})
            elif number(start_td) and number(end_td) and end_td > start_td:
                self._complete(state, frame.get("t"))
        self.previous_live = live if known_state else None
        return play_id

    def _observe_holder(self, frame, state):
        entities = frame.get("entities") if isinstance(frame, dict) else None
        if not isinstance(entities, list):
            return
        ball = next((entity for entity in entities if isinstance(entity, dict) and entity.get("role") == "BALL"), None)
        if not ball:
            return
        holder_id = ball.get("holder_id")
        holder = next((entity for entity in entities if isinstance(entity, dict) and entity.get("id") == holder_id and entity.get("role") != "BALL"), None)
        if not holder:
            return
        if holder.get("side") == "offense":
            self.current["last_offensive_holder"] = {"id": holder_id, "role": holder.get("role"), "position_code": holder.get("position_code")}
        elif holder.get("side") == "defense" and not self.current.get("turnover"):
            last = self.current.get("last_offensive_holder")
            if not last:
                return
            code, role = last.get("position_code"), last.get("role")
            if (role == "QB" or code == 1) and state.get("ball_state") == 9:
                kind = "interception"
            elif role not in (None, "UNKNOWN", "QB", "BALL") or (number(code) and 1 < code <= 10):
                kind = "fumble"
            else:
                return
            self.current["turnover"] = {
                "type": kind, "t": frame.get("t"), "ball_state": state.get("ball_state"),
                "last_offensive_holder": last, "defensive_holder_id": holder_id,
                "classification": "inferred",
            }

    def _complete(self, state, timestamp):
        start = self.current["start"]
        if not self.current["confirmed_start"]:
            self._write("incomplete", "play_already_in_progress")
            return
        if start.get("down") == 6:
            self._write("incomplete", "conversion_outcome_not_mapped")
            return
        a, b = start.get("touchdowns"), state.get("touchdowns")
        if not (number(a) and number(b) and a >= 0 and b >= a and float(a).is_integer() and float(b).is_integer()):
            self._write("incomplete", "touchdown_counter_unavailable_or_reset")
            return
        if not number(start.get("distance_to_goal")) or (a == b and not number(state.get("distance_to_goal"))):
            self._write("incomplete", "distance_unavailable")
            return
        normalized = dict(state)
        normalized["touchdowns"] = int(b)
        start["touchdowns"] = int(a)
        self._write("complete", end={"t": timestamp, "state": normalized})

    def close(self):
        # A disconnected stream cannot provide a trustworthy play result.
        self.current = None
