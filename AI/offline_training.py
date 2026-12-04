"""Convert recorded Retro Bowl plays into offline DQN transitions."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
import json
import math
from pathlib import Path

from reward import play_reward, turnover_penalty_for
from running_dqn import ACTIONS, Transition, encode_state
from yardage_review import RESULT_TIMEOUT_MS, suspicious
from model_version import model_for_play


ACTION_DURATION_MS = 150.0
KEY_ACTIONS = {"KeyW": "w", "KeyA": "a", "KeyS": "s", "KeyD": "d"}
ACTION_INDEX = {action: index for index, action in enumerate(ACTIONS)}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _play_reward(play):
    if model_for_play(play) != "v2":
        return None
    if play.get("start_down") == 99:
        return None
    if (_number(play.get("result_t")) and _number(play.get("dead_ball_t"))
            and play["result_t"] - play["dead_ball_t"] > RESULT_TIMEOUT_MS):
        return None
    turnover = play.get("turnover") or {}
    kind = turnover.get("type")
    if kind in ("fumble", "interception"):
        if suspicious(play.get("reported_yards_gained", play.get("yards_gained"))):
            return None
        return -turnover_penalty_for(kind)
    yards = play.get("yards_gained")
    if kind == "turnover_on_downs" and play.get("yardage_reference") != "starting_offense":
        start, end = play.get("start_distance_to_goal"), play.get("end_distance_to_goal")
        yards = start - (100.0 - end) if _number(start) and _number(end) else None
    if not _number(yards):
        return None
    if suspicious(yards):
        return None
    touchdowns = play.get("touchdowns")
    if not _number(touchdowns):
        touchdowns = 0
    return play_reward(yards, int(touchdowns),
                       turnovers=1 if kind == "turnover_on_downs" else 0,
                       turnover_type=kind)


def _observation(frame):
    entities = frame.get("entities") if isinstance(frame, dict) else None
    if not isinstance(entities, list):
        return None
    offense = [p for p in entities if isinstance(p, dict) and p.get("side") == "offense"]
    runner = next((p for p in offense if p.get("role") == "RB" or p.get("position_code") == 2), None)
    if runner is None:
        return None
    game = frame.get("game_state") if isinstance(frame.get("game_state"), dict) else {}
    return {
        "runner": {**runner, "has_ball": runner.get("has_ball") is True},
        "teammates": [p for p in offense if p.get("id") != runner.get("id")],
        "defenders": [p for p in entities if isinstance(p, dict) and p.get("side") == "defense"],
        "game": {
            "down": game.get("down"), "yards_to_go": game.get("yards_to_go"),
            "distance_to_goal": game.get("distance_to_goal"),
            "drive_direction": game.get("drive_direction"),
            "running_play": game.get("running_play"),
        },
    }


def _action_events(frames):
    explicit, keyboard, suppressed = [], [], []
    for frame in frames:
        inputs = frame.get("inputs") if isinstance(frame.get("inputs"), dict) else {}
        for event in inputs.get("events", []):
            if not isinstance(event, dict) or not _number(event.get("t")):
                continue
            if event.get("type") == "action":
                action = event.get("action")
                source = event.get("source")
                if source == "model_v2":
                    if action == "tap" and event.get("key") in ACTION_INDEX:
                        suppressed.append((float(event["t"]), event["key"]))
                    continue  # These experiences are already in the online replay file.
                if action == "wait":
                    explicit.append((float(event["t"]), "wait"))
                elif action == "tap" and event.get("key") in ACTION_INDEX:
                    explicit.append((float(event["t"]), event["key"]))
            elif (event.get("type") == "key_down" and event.get("key") in KEY_ACTIONS
                  and not event.get("repeat")):
                keyboard.append((float(event["t"]), KEY_ACTIONS[event["key"]]))
    # Explicit controller/model actions are paired with the raw key event they caused.
    actions = list(explicit)
    for t, key in keyboard:
        if not any(k == key and abs(et - t) <= 100 for et, k in explicit + suppressed):
            actions.append((t, key))
    actions.sort()
    return actions


def _signature(path):
    if not path.exists():
        return None
    stat = path.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def build_offline_replay(frames_path: Path, plays_path: Path, output_path: Path):
    """Build an idempotent replay dataset from current frame and play logs."""
    frames_path, plays_path, output_path = map(Path, (frames_path, plays_path, output_path))
    metadata_path = output_path.with_suffix(output_path.suffix + ".meta.json")
    signatures = {"frames": _signature(frames_path), "plays": _signature(plays_path),
                  "reward_version": "v2_only_yards_minus_2_5_exclude_below_minus_five_timeout8s_v8"}
    if output_path.exists() and metadata_path.exists():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            if metadata.get("sources") == signatures:
                return metadata
        except (OSError, json.JSONDecodeError):
            pass

    frame_groups = defaultdict(list)
    if frames_path.exists():
        with frames_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    frame = json.loads(line)
                except json.JSONDecodeError:  # Ignore a partially written final line.
                    continue
                play_id, timestamp = frame.get("play_id"), frame.get("t")
                if play_id is not None and _number(timestamp) and _observation(frame):
                    frame_groups[play_id].append((float(timestamp), frame))

    outcomes = {}
    if plays_path.exists():
        with plays_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    play = json.loads(line)
                except json.JSONDecodeError:
                    continue
                reward = _play_reward(play)
                if reward is not None and (play.get("status") == "complete" or (play.get("turnover") or {}).get("type") in ("fumble", "interception")):
                    outcomes[play.get("play_id")] = reward

    destination = output_path.with_suffix(output_path.suffix + ".tmp")
    transition_count = play_count = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as out:
        for play_id, play_frames in frame_groups.items():
            if play_id not in outcomes:
                continue
            play_frames.sort(key=lambda row: row[0])
            times = [row[0] for row in play_frames]
            frames = [row[1] for row in play_frames]
            actions = _action_events(frames)
            transitions = []
            for action_index, (action_t, action) in enumerate(actions):
                next_action_t = actions[action_index + 1][0] if action_index + 1 < len(actions) else math.inf
                if next_action_t < action_t + ACTION_DURATION_MS:
                    continue
                state_index = bisect_right(times, action_t) - 1
                next_index = bisect_left(times, action_t + ACTION_DURATION_MS)
                if state_index < 0 or next_index >= len(frames):
                    continue
                state = _observation(frames[state_index])
                next_state = _observation(frames[next_index])
                if state is None or next_state is None:
                    continue
                if state["game"].get("running_play") is not True or not state["runner"].get("has_ball"):
                    continue
                transitions.append(Transition(
                    state=encode_state(state), action=ACTION_INDEX[action], reward=0.0,
                    next_state=encode_state(next_state), done=False,
                ))
            if not transitions:
                continue
            transitions[-1].reward = float(outcomes[play_id])
            transitions[-1].done = True
            for item in transitions:
                out.write(json.dumps(item.__dict__, separators=(",", ":")) + "\n")
            transition_count += len(transitions)
            play_count += 1
    destination.replace(output_path)
    metadata = {"sources": signatures, "transitions": transition_count, "plays": play_count}
    metadata_path.write_text(json.dumps(metadata, separators=(",", ":")), encoding="utf-8")
    return metadata
