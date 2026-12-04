"""Compare two greedy DQN games with two games that always wait."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]


def load_baseline(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    games = [g for g in data.get("games", []) if g.get("mode") == "straight" and g.get("completed")]
    yards = [p["yards_gained"] for g in games for p in g.get("plays", [])
             if isinstance(p.get("yards_gained"), (int, float)) and not isinstance(p.get("yards_gained"), bool)]
    if len(games) < 2 or not yards:
        raise ValueError("Baseline must contain at least two completed straight-ahead games with yardage.")
    return {"games_completed": len(games), "plays_with_yardage": len(yards),
            "average_yards": sum(yards) / len(yards), "source": str(path)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout-minutes", type=float, default=30,
                        help="Maximum time to wait for all games (default: 30 minutes).")
    parser.add_argument("--AI-only", "--ai-only", action="store_true",
                        help="Run four AI games against a previous straight-ahead baseline.")
    parser.add_argument("--baseline", type=Path,
                        help="Previous summary.json containing straight-ahead games; defaults to the most recent valid run.")
    parser.add_argument("--model", type=Path, default=ROOT / "models" / "running_dqn_v2.pt",
                        help="DQN checkpoint to evaluate; relative paths are resolved from the current directory.")
    args = parser.parse_args()
    if args.timeout_minutes <= 0:
        parser.error("--timeout-minutes must be positive")
    if args.baseline and not args.AI_only:
        parser.error("--baseline requires --AI-only")
    baseline = None
    if args.AI_only:
        candidates = [args.baseline] if args.baseline else sorted(
            (ROOT / "data" / "test").glob("*/summary.json"), reverse=True)
        for path in candidates:
            try:
                baseline = load_baseline(path.resolve())
                break
            except (OSError, ValueError, json.JSONDecodeError, TypeError, KeyError):
                continue
        if baseline is None:
            raise SystemExit("No completed straight-ahead baseline found. Run without --AI-only first, or supply --baseline PATH.")
        print(f"Using straight-ahead baseline: {baseline['source']}", flush=True)
    checkpoint = args.model.resolve()
    if not checkpoint.is_file():
        raise SystemExit(f"Model checkpoint not found: {checkpoint}")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:8]
    destination = ROOT / "data" / "test" / run_id
    destination.mkdir(parents=True)
    frozen = destination / "model.pt"
    shutil.copyfile(checkpoint, frozen)
    checkpoint_hash = hashlib.sha256(frozen.read_bytes()).hexdigest()
    jobs = []
    print(f"Results: {destination}", flush=True)
    try:
        for mode in (("ai",) * 4 if args.AI_only else ("ai", "ai", "straight", "straight")):
            number = len(jobs) + 1
            instance = f"eval_{run_id}_{number}"
            output = destination / f"game_{number}.json"
            log = (destination / f"game_{number}.log").open("w", encoding="utf-8")
            command = [sys.executable, "-u", str(ROOT / "browser_control.py"),
                       "--instance", instance, "--evaluation", mode,
                       "--evaluation-output", str(output), "--evaluation-model", str(frozen)]
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE,
                                       stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
            jobs.append({"mode": mode, "instance": instance, "process": process,
                         "output": output, "log": log})
            print(f"Started game {number}: {mode}", flush=True)
        deadline = time.monotonic() + args.timeout_minutes * 60
        while any(job["process"].poll() is None for job in jobs) and time.monotonic() < deadline:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Interrupted; stopping games.", flush=True)
    finally:
        for job in jobs:
            process = job["process"]
            if process.poll() is None:
                try:
                    process.stdin.write(b"quit\n")
                    process.stdin.flush()
                    process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            job["log"].close()

    results = []
    for job in jobs:
        try:
            result = json.loads(job["output"].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            result = {"instance": job["instance"], "mode": job["mode"],
                      "completed": False, "plays": []}
        result["exit_code"] = job["process"].returncode
        results.append(result)
    summaries = {}
    for mode in ("ai", "straight"):
        games = [game for game in results if game["mode"] == mode]
        yards = [play["yards_gained"] for game in games if game["completed"]
                 for play in game["plays"] if isinstance(play.get("yards_gained"), (int, float))]
        summaries[mode] = {"games_completed": sum(game["completed"] for game in games),
                           "plays_with_yardage": len(yards),
                           "average_yards": sum(yards) / len(yards) if yards else None}
    if baseline is not None:
        summaries["straight"] = baseline
    output = {"checkpoint_path": str(checkpoint), "checkpoint_sha256": checkpoint_hash, "evaluation": "greedy AI versus wait-only",
              "summary": summaries, "games": results}
    (destination / "summary.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(json.dumps(summaries, indent=2), flush=True)
    print(f"Summary: {destination / 'summary.json'}", flush=True)
    if any(not game["completed"] for game in results):
        print("Some games did not reach the RESULT screen; inspect the game logs.", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
