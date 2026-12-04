from __future__ import annotations

import json
import logging
import time
import threading
import math
from collections import deque
from contextlib import asynccontextmanager
from itertools import islice
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from import_roster import import_save
from play_tracker import PlayTracker
from offline_training import build_offline_replay
from running_dqn import RunningDQN, Transition, STATE_SIZE, ACTIONS
from running_dqn_v3 import QNetworkV3, STATE_SIZE_V3
from yardage_review import RESULT_TIMEOUT_MS, suspicious
from model_version import model_for_play
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_FILE = DATA_DIR / "retrobowl_frames.jsonl"
PLAY_FILE = DATA_DIR / "retrobowl_plays.jsonl"
ACTIVE_ROSTER = BASE_DIR / "rosters" / "active.txt"
SAVE_FILE = BASE_DIR / "savedata.ini"
logger = logging.getLogger("uvicorn.error")
last_save_signature = None
next_roster_check = 0.0
roster_error = None
clients: set[WebSocket] = set()
recording = True
frame_count = 0
received_count = 0
latest_frame: Any = None
game_streams: list[WebSocket] = []
display_stream: WebSocket | None = None
stream_models: dict[WebSocket, str] = {}
model_received = {"v2": 0, "v3": 0, "unknown": 0}
model_metrics_lock = threading.Lock()
model_metrics_cache = None
action_stats_lock = threading.Lock()
action_stats_cache = {"results": {}, "frames": None}
trainer_lock = threading.Lock()
trainer = None
trainer_v3 = None


def get_trainer():
    global trainer
    if trainer is None:
        demonstrations = DATA_DIR / "running_demonstrations_v2.jsonl"
        dataset = build_offline_replay(DATA_FILE, PLAY_FILE, demonstrations)
        trainer = RunningDQN(BASE_DIR / "models" / "running_dqn_v2.pt",
                             DATA_DIR / "running_replay_v2.jsonl", demonstrations,
                             dataset.get("sources"))
    return trainer


def get_trainer_v3():
    global trainer_v3
    if trainer_v3 is None:
        trainer_v3 = RunningDQN(BASE_DIR / "models" / "running_dqn_v3.pt",
            DATA_DIR / "running_replay_v3.jsonl", DATA_DIR / "running_demonstrations_v3.jsonl",
            network_class=QNetworkV3, state_size=STATE_SIZE_V3, model_kind="v3")
    return trainer_v3


class DecisionRequest(BaseModel):
    state: list[float] = Field(min_length=STATE_SIZE, max_length=STATE_SIZE)


class EpisodeTransition(BaseModel):
    state: list[float] = Field(min_length=STATE_SIZE, max_length=STATE_SIZE)
    action: int = Field(ge=0, lt=len(ACTIONS))
    next_state: list[float] = Field(min_length=STATE_SIZE, max_length=STATE_SIZE)


class EpisodeRequest(BaseModel):
    transitions: list[EpisodeTransition] = Field(min_length=1, max_length=1000)
    reward: float
    yards_gained: float | None = None


class DecisionRequestV3(BaseModel):
    state: list[float] = Field(min_length=STATE_SIZE_V3, max_length=STATE_SIZE_V3)


class EpisodeTransitionV3(BaseModel):
    state: list[float] = Field(min_length=STATE_SIZE_V3, max_length=STATE_SIZE_V3)
    action: int = Field(ge=0, lt=len(ACTIONS))
    reward: float
    next_state: list[float] = Field(min_length=STATE_SIZE_V3, max_length=STATE_SIZE_V3)


class EpisodeRequestV3(BaseModel):
    transitions: list[EpisodeTransitionV3] = Field(min_length=1, max_length=1000)
    reward: float
    yards_gained: float | None = None


def sync_roster():
    global last_save_signature, next_roster_check, roster_error
    now = time.monotonic()
    if now < next_roster_check:
        return
    next_roster_check = now + 2
    try:
        info = SAVE_FILE.stat()
        signature = (info.st_mtime_ns, info.st_size)
        if signature == last_save_signature:
            return
        snapshot, count = import_save(SAVE_FILE)
        last_save_signature = signature
        roster_error = None
        logger.info("Imported %s players from savedata.ini (roster %s)", count, snapshot)
    except FileNotFoundError:
        last_save_signature = None
        roster_error = None
    except (OSError, ValueError, UnicodeError) as error:
        message = str(error)
        if message != roster_error:
            logger.warning("Could not import savedata.ini: %s", message)
        roster_error = message


def file_size() -> int:
    return DATA_FILE.stat().st_size if DATA_FILE.exists() else 0


def count_lines() -> int:
    if not DATA_FILE.exists():
        return 0
    with DATA_FILE.open("rb") as handle:
        return sum(1 for _ in handle)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global frame_count
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    frame_count = count_lines()
    sync_roster()
    yield


app = FastAPI(title="Retro Bowl Local Dashboard", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def trainer_status(agent):
    return {"online_plays": agent.online_plays, "offline_transitions": agent.offline_transitions, "replay_samples": len(agent.memory),
            "epsilon": agent.epsilon, "actions": agent.steps, "updates": agent.updates,
            "offline_updates": agent.offline_training_updates}


@app.get("/api/agent/status")
def shared_agent_status():
    with trainer_lock:
        return trainer_status(get_trainer())


@app.post("/api/agent/action")
def shared_agent_action(request: DecisionRequest):
    with trainer_lock:
        agent = get_trainer()
        return {"action": agent.choose_action(request.state)}


@app.post("/api/agent/episode")
def shared_agent_episode(request: EpisodeRequest):
    with trainer_lock:
        if suspicious(request.yards_gained):
            return {"updates": 0, "skipped": "yardage_below_minus_five"}
        agent = get_trainer()
        transitions = [Transition(state=t.state, action=t.action, reward=0.0,
                                  next_state=t.next_state, done=False)
                       for t in request.transitions]
        updates = agent.remember_episode(transitions, request.reward)
        chart_file = DATA_DIR / "running_training_plays.jsonl"
        with chart_file.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({"play": agent.online_plays, "yards": request.yards_gained}, allow_nan=False) + "\n")
        return {"updates": updates, **trainer_status(agent)}


@app.get("/api/agent/v3/status")
def shared_agent_v3_status():
    with trainer_lock:
        return trainer_status(get_trainer_v3())


@app.post("/api/agent/v3/action")
def shared_agent_v3_action(request: DecisionRequestV3):
    with trainer_lock:
        return {"action": get_trainer_v3().choose_action(request.state)}


@app.post("/api/agent/v3/episode")
def shared_agent_v3_episode(request: EpisodeRequestV3):
    with trainer_lock:
        if suspicious(request.yards_gained):
            return {"updates": 0, "skipped": "yardage_below_minus_five"}
        agent = get_trainer_v3()
        if not math.isfinite(request.reward) or any(not math.isfinite(t.reward) for t in request.transitions):
            return JSONResponse({"error": "Rewards must be finite"}, status_code=422)
        transitions = [Transition(state=t.state, action=t.action, reward=t.reward,
                                  next_state=t.next_state, done=False) for t in request.transitions]
        updates = agent.remember_episode(transitions, request.reward)
        return {"updates": updates, **trainer_status(agent)}


@app.get("/")
async def dashboard():
    return FileResponse(BASE_DIR / "index.html", media_type="text/html")


@app.get("/api/status")
async def status():
    sync_roster()
    snapshot = ACTIVE_ROSTER.read_text(encoding="utf-8").strip() if ACTIVE_ROSTER.exists() and not roster_error else None
    active_models = list(dict.fromkeys(stream_models[stream] for stream in game_streams if stream in stream_models))
    return {"recording": recording, "frame_count": frame_count, "received_count": received_count, "file_size": file_size(), "roster_error": roster_error, "roster_snapshot": snapshot,
            "active_model": active_models[0] if active_models else None, "active_models": active_models}


@app.get("/api/model-metrics")
def model_metrics(model: Literal["v2", "v3", "all"] = "all"):
    """Count saved frame bytes and frames per model, incrementally and across restarts."""
    global model_metrics_cache
    with model_metrics_lock:
        cache_path = DATA_DIR / "model_frame_metrics.json"
        try:
            info = DATA_FILE.stat()
            identity = [info.st_dev, info.st_ino]
        except FileNotFoundError:
            info, identity = None, None
        cached = model_metrics_cache
        if cached is None:
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                cached = None
        if (not isinstance(cached, dict) or cached.get("version") != 1 or
                cached.get("identity") != identity or not isinstance(cached.get("offset"), int) or
                (info and cached["offset"] > info.st_size)):
            cached = {"version": 1, "identity": identity, "offset": 0,
                      "counts": {k: {"frames": 0, "bytes": 0} for k in ("v2", "v3", "unknown")}}
        if info:
            with DATA_FILE.open("rb") as handle:
                handle.seek(cached["offset"])
                while handle.tell() < info.st_size:
                    position = handle.tell()
                    line = handle.readline()
                    if not line.endswith(b"\n"):
                        handle.seek(position)
                        break
                    try:
                        frame = json.loads(line)
                        version = frame.get("model_version") if isinstance(frame, dict) else None
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        version = None
                    if version not in ("v2", "v3"):
                        version = "unknown"
                    cached["counts"][version]["frames"] += 1
                    cached["counts"][version]["bytes"] += len(line)
                cached["offset"] = handle.tell()
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cached, separators=(",", ":")), encoding="utf-8")
            tmp.replace(cache_path)
        model_metrics_cache = cached
        keys = ("v2", "v3", "unknown") if model == "all" else (model,)
        return {"frame_count": sum(cached["counts"][k]["frames"] for k in keys),
                "file_size": sum(cached["counts"][k]["bytes"] for k in keys),
                "received_count": sum(model_received[k] for k in keys)}


@app.post("/api/recording/{action}")
async def set_recording(action: str):
    global recording
    if action not in {"start", "pause"}:
        return JSONResponse({"error": "action must be start or pause"}, status_code=400)
    recording = action == "start"
    return {"recording": recording}


@app.post("/api/clear")
async def clear_log():
    global frame_count
    DATA_FILE.write_text("", encoding="utf-8")
    frame_count = 0
    return {"frame_count": frame_count, "file_size": 0}


@app.get("/api/download")
async def download_log():
    if not DATA_FILE.exists():
        DATA_FILE.write_text("", encoding="utf-8")
    return FileResponse(DATA_FILE, media_type="application/x-ndjson", filename=DATA_FILE.name)


@app.get("/api/download-plays")
async def download_plays():
    if not PLAY_FILE.exists():
        PLAY_FILE.write_text("", encoding="utf-8")
    return FileResponse(PLAY_FILE, media_type="application/x-ndjson", filename=PLAY_FILE.name)


@app.get("/api/play-yardage")
def play_yardage(model: Literal["v2", "v3", "all"] = "all"):
    """Return recorded plays with known yardage in completion order."""
    points = deque(maxlen=500)
    recent_runs = deque(maxlen=500)
    total = 0
    yardage_sum = 0.0
    known_count = 0
    if PLAY_FILE.exists():
        with PLAY_FILE.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    play = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if model != "all" and model_for_play(play) != model:
                    continue
                if play.get("status") != "complete":
                    continue
                total += 1
                if (isinstance(play.get("result_t"), (int, float)) and isinstance(play.get("dead_ball_t"), (int, float))
                        and play["result_t"] - play["dead_ball_t"] > RESULT_TIMEOUT_MS):
                    recent_runs.append(None)
                    continue
                yards = play.get("yards_gained")
                if ((play.get("turnover") or {}).get("type") == "turnover_on_downs"
                        and play.get("yardage_reference") != "starting_offense"):
                    start, end = play.get("start_distance_to_goal"), play.get("end_distance_to_goal")
                    yards = start - (100.0 - end) if isinstance(start, (int, float)) and isinstance(end, (int, float)) else None
                if isinstance(yards, bool) or not isinstance(yards, (int, float)) or not math.isfinite(yards):
                    recent_runs.append(None)
                    continue
                recent_runs.append(yards)
                yardage_sum += yards
                known_count += 1
                points.append({"play": total, "yards": yards})
    averages = {"all": {"average": yardage_sum / known_count if known_count else None,
                         "known": known_count, "runs": total}}
    recent = list(recent_runs)
    for length in (50, 100, 500):
        window = recent[-length:]
        values = [v for v in window if v is not None]
        averages[str(length)] = {"average": sum(values) / len(values) if values else None,
                                 "known": len(values), "runs": len(window)}
    return {"total": total, "plays": list(points), "averages": averages}


@app.get("/api/action-yardage")
def action_yardage(model: Literal["v2", "v3", "all"] = "all"):
    """Compare play yardage by action, using linked telemetry events."""
    with action_stats_lock:
        now = time.monotonic()
        previous = action_stats_cache["results"].get(model)
        if previous is not None and now - previous["at"] < 60:
            return previous["data"]
        plays = {}
        if PLAY_FILE.exists():
            with PLAY_FILE.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        p = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if p.get("status") != "complete" or not p.get("play_id"):
                        continue
                    if model != "all" and model_for_play(p) != model:
                        continue
                    dead, result = p.get("dead_ball_t"), p.get("result_t")
                    if isinstance(dead, (int, float)) and isinstance(result, (int, float)) and result - dead > RESULT_TIMEOUT_MS:
                        continue
                    yards = p.get("yards_gained")
                    if (p.get("turnover") or {}).get("type") == "turnover_on_downs" and p.get("yardage_reference") != "starting_offense":
                        start, end = p.get("start_distance_to_goal"), p.get("end_distance_to_goal")
                        yards = start - (100.0 - end) if isinstance(start, (int, float)) and isinstance(end, (int, float)) else None
                    if isinstance(yards, (int, float)) and not isinstance(yards, bool) and math.isfinite(yards):
                        plays[p["play_id"]] = yards
        cache_path = DATA_DIR / "action_yardage_cache.json"
        try:
            frame_info = DATA_FILE.stat()
            identity = [frame_info.st_dev, frame_info.st_ino]
        except FileNotFoundError:
            frame_info, identity = None, None
        cached = action_stats_cache.get("frames")
        if cached is None:
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                cached = None
        if (not isinstance(cached, dict) or cached.get("version") != 1 or
                cached.get("identity") != identity or not isinstance(cached.get("offset"), int) or
                (frame_info and cached["offset"] > frame_info.st_size)):
            cached = {"version": 1, "identity": identity, "offset": 0, "observed": {}}
        observed = cached["observed"]
        if frame_info:
            with DATA_FILE.open("rb") as handle:
                handle.seek(cached["offset"])
                while True:
                    position = handle.tell()
                    line = handle.readline()
                    if not line:
                        break
                    if not line.endswith(b"\n"):
                        handle.seek(position)
                        break
                    try:
                        frame = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    pid = frame.get("play_id")
                    if not isinstance(pid, str):
                        continue
                    entry = observed.setdefault(pid, {"actions": [], "model": False})
                    actions = set(entry["actions"])
                    for event in (frame.get("inputs") or {}).get("events", []):
                        if not isinstance(event, dict):
                            continue
                        if event.get("type") == "key_down" and event.get("key") in ("KeyW", "KeyA", "KeyS", "KeyD"):
                            actions.add(event["key"][-1].lower())
                        if event.get("type") == "action":
                            if event.get("source") in ("model", "model_v2", "model_v3"):
                                entry["model"] = True
                            if event.get("action") == "wait" and event.get("source") in ("model", "model_v2", "model_v3"):
                                actions.add("wait")
                            elif event.get("action") == "tap" and event.get("key") in ("w", "a", "s", "d"):
                                actions.add(event["key"])
                    entry["actions"] = sorted(actions)
                cached["offset"] = handle.tell()
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            temporary = cache_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(cached, separators=(",", ":")), encoding="utf-8")
            temporary.replace(cache_path)
        action_stats_cache["frames"] = cached
        observed = {pid: info for pid, info in observed.items() if pid in plays}
        comparisons = []
        for action in ("w", "a", "s", "d", "wait"):
            # Wait is only explicitly logged for model actions, so exclude human-only plays.
            eligible = [(plays[pid], info) for pid, info in observed.items() if action != "wait" or info["model"]]
            yes = [yards for yards, info in eligible if action in info["actions"]]
            no = [yards for yards, info in eligible if action not in info["actions"]]
            comparisons.append({"action": action, "with_count": len(yes), "without_count": len(no),
                "with_mean": sum(yes) / len(yes) if yes else None,
                "without_mean": sum(no) / len(no) if no else None})
        data = {"comparisons": comparisons, "matched_plays": len(observed)}
        action_stats_cache["results"][model] = {"at": time.monotonic(), "data": data}
        return data


@app.get("/api/frames")
async def read_frames(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200)):
    if not DATA_FILE.exists():
        return {"offset": 0, "total": 0, "lines": []}
    total = frame_count
    offset = min(offset, max(0, ((total - 1) // limit) * limit)) if total else 0
    with DATA_FILE.open("r", encoding="utf-8") as handle:
        lines = [line.rstrip("\r\n") for line in islice(handle, offset, offset + limit)]
    return {"offset": offset, "total": total, "lines": lines}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    global frame_count, received_count, latest_frame, display_stream
    await websocket.accept()
    clients.add(websocket)
    was_live_play = False
    play_tracker = PlayTracker(PLAY_FILE)
    pre_play_events = []
    if latest_frame is not None:
        await websocket.send_text(json.dumps({"type": "frame", "frame": latest_frame, "received_count": received_count, "frame_count": frame_count, "file_size": file_size()}, separators=(",", ":")))
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                frame = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"type": "error", "message": "Frame must be valid JSON"}))
                continue
            if websocket not in game_streams:
                game_streams.append(websocket)
            version = frame.get("model_version") if isinstance(frame, dict) else None
            if version in ("v2", "v3"):
                stream_models[websocket] = version
            model_received[version if version in ("v2", "v3") else "unknown"] += 1
            if display_stream is None:
                display_stream = game_streams[0]
            received_count += 1
            state = frame.get("game_state") if isinstance(frame, dict) else None
            state = state if isinstance(state, dict) else {}
            pass_in_progress = state.get("passing_play") is True or (
                state.get("running_play") is False and type(state.get("ball_state")) is int
                and state["ball_state"] in (1, 2, 3)
            )
            turnover_return = (play_tracker.current is not None and not play_tracker.current.get("dead_ball_seen")
                               and type(state.get("ball_state")) is int and state["ball_state"] in (9, 10, 13))
            live_play = state.get("ball_dead") is False and (state.get("running_play") is True or pass_in_progress or turnover_return)
            dead_ball_end = was_live_play and state.get("ball_dead") is True
            inputs = frame.get("inputs") if isinstance(frame, dict) else None
            inputs = inputs if isinstance(inputs, dict) else {}
            events = inputs.get("events") if isinstance(inputs.get("events"), list) else []
            timestamp = frame.get("t") if isinstance(frame, dict) else None
            if recording and not live_play and not dead_ball_end:
                pre_play_events.extend(event for event in events if isinstance(event, dict))
                if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
                    pre_play_events = [event for event in pre_play_events if isinstance(event.get("t"), (int, float)) and 0 <= timestamp - event["t"] <= 2000]
                pre_play_events = pre_play_events[-100:]
            elif recording and live_play and not was_live_play:
                if pre_play_events:
                    inputs["pre_play_events"] = pre_play_events
                pre_play_events = []
            elif not recording:
                pre_play_events = []
            snapshot_id = None
            if recording:
                sync_roster()
                if not roster_error and ACTIVE_ROSTER.exists():
                    candidate = ACTIVE_ROSTER.read_text(encoding="utf-8").strip()
                    if len(candidate) == 64 and all(c in "0123456789abcdef" for c in candidate):
                        snapshot_id = candidate
            play_id = play_tracker.observe(frame, recording, live_play, snapshot_id)
            if recording and (live_play or dead_ball_end):
                if isinstance(frame, dict):
                    if snapshot_id:
                        frame["roster_snapshot"] = snapshot_id
                    if play_id:
                        frame["play_id"] = play_id
                    raw = json.dumps(frame, ensure_ascii=False, separators=(",", ":"))
                with DATA_FILE.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(raw)
                    handle.write("\n")
                frame_count += 1
            was_live_play = recording and live_play
            if websocket is not display_stream:
                continue
            latest_frame = frame
            message = json.dumps({"type": "frame", "frame": frame, "received_count": received_count, "frame_count": frame_count, "file_size": file_size()}, separators=(",", ":"))
            stale: list[WebSocket] = []
            for client in tuple(clients):
                if client is websocket:
                    continue
                try:
                    await client.send_text(message)
                except Exception:
                    stale.append(client)
            for client in stale:
                clients.discard(client)
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(websocket)
        stream_models.pop(websocket, None)
        if websocket in game_streams:
            game_streams.remove(websocket)
        if websocket is display_stream:
            display_stream = game_streams[0] if game_streams else None
            latest_frame = None
        play_tracker.close()
