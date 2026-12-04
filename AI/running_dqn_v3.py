"""Compact running state and one-second action progress rewards."""
import math
from torch import nn
from running_dqn import ACTIONS, _clamp

DEFENDERS = 11
STATE_SIZE_V3 = 8 + DEFENDERS * 5
PROGRESS_WEIGHT = 0.1
WORLD_UNITS_PER_YARD = 20.0
HORIZON_MS = 1000.0


def encode_state_v3(observation):
    runner = observation.get("runner") or {}
    game = observation.get("game") or {}
    direction = -1 if game.get("drive_direction") == -1 else 1
    rx, ry = float(runner.get("x") or 0), float(runner.get("y") or 0)
    vx, vy = float(runner.get("vx") or 0), float(runner.get("vy") or 0)
    values = [_clamp(rx, 2600), _clamp(ry, 540), _clamp(vx * direction, 600),
              _clamp(vy, 600), _clamp(game.get("down"), 6),
              _clamp(game.get("yards_to_go"), 20), _clamp(game.get("distance_to_goal"), 100), direction]
    players = []
    for p in observation.get("defenders") or []:
        x, y = p.get("x"), p.get("y")
        if not isinstance(x, (int, float)) or not isinstance(y, (int, float)) or not math.isfinite(x) or not math.isfinite(y):
            continue
        players.append(((x-rx)**2 + (y-ry)**2, str(p.get("id", "")), p))
    players.sort(key=lambda item: (item[0], item[1]))
    for _, _, p in players[:DEFENDERS]:
        values.extend([1.0, _clamp((p["x"]-rx)*direction, 2000), _clamp(p["y"]-ry, 540),
                       _clamp((float(p.get("vx") or 0)-vx)*direction, 800),
                       _clamp(float(p.get("vy") or 0)-vy, 800)])
    values.extend([0.0] * (STATE_SIZE_V3-len(values)))
    return values


class QNetworkV3(nn.Module):
    def __init__(self):
        super().__init__()
        self.layers = nn.Sequential(nn.Linear(STATE_SIZE_V3, 64), nn.ReLU(),
                                    nn.Linear(64, 64), nn.ReLU(), nn.Linear(64, len(ACTIONS)))

    def forward(self, state):
        return self.layers(state)


def apply_progress_rewards(transitions, samples, direction):
    """Credit each action for displacement over its next second, capped at dead ball.

    Samples are (game time in ms, runner world x), ending at the dead ball.
    Overlapping action windows intentionally share progress.
    """
    if direction not in (-1, 1) or not samples:
        raise ValueError("Missing drive direction or runner position samples")
    samples = sorted(samples)
    for transition, start_t, start_x in transitions:
        end_t = min(start_t + HORIZON_MS, samples[-1][0])
        end_x = samples[-1][1]
        for index, (timestamp, x) in enumerate(samples):
            if timestamp >= end_t:
                if index and timestamp > end_t and samples[index-1][0] < end_t:
                    before_t, before_x = samples[index-1]
                    x = before_x + (x-before_x) * (end_t-before_t) / (timestamp-before_t)
                end_x = x
                break
        transition.reward = PROGRESS_WEIGHT * (end_x-start_x) * direction / WORLD_UNITS_PER_YARD
