"""Reward a completed play using net yards and touchdowns scored."""

import math

TOUCHDOWN_REWARD = 10.0
TURNOVER_PENALTY = 10.0
FUMBLE_PENALTY = 20.0
MIN_REWARD_YARDS = 2.5


def turnover_penalty_for(kind: str | None = None) -> float:
    """Return the fixed penalty for a fumble or interception."""
    if kind == "fumble":
        return FUMBLE_PENALTY
    if kind == "turnover_on_downs":
        return 0.0
    return TURNOVER_PENALTY


def yardage_reward(yards_gained: float) -> float:
    """Subtract the straight-ahead baseline from the net yards gained."""
    return yards_gained - MIN_REWARD_YARDS


def yards_gained(start_distance_to_goal: float, end_distance_to_goal: float) -> float:
    """Calculate net yards from distances to the same goal before and after a play."""
    if not math.isfinite(start_distance_to_goal) or not math.isfinite(end_distance_to_goal):
        raise ValueError("Both distances must be finite numbers")
    return start_distance_to_goal - end_distance_to_goal


def play_reward(yards_gained: float, touchdowns: int = 0, turnovers: int = 0,
                turnover_type: str | None = None) -> float:
    """Return the yardage reward plus touchdown bonus, or a turnover penalty."""
    if turnovers and turnover_type != "turnover_on_downs":
        return -turnover_penalty_for(turnover_type)
    return yardage_reward(yards_gained) + touchdowns * TOUCHDOWN_REWARD


def reward_from_play(start_distance_to_goal: float, end_distance_to_goal: float,
                     start_touchdowns: int, end_touchdowns: int, turnovers: int = 0,
                     turnover_type: str | None = None) -> float:
    """Calculate reward from the play's start and end values."""
    if isinstance(turnovers, bool) or not isinstance(turnovers, int) or turnovers < 0:
        raise ValueError("Turnovers must be a nonnegative integer")
    if turnovers and turnover_type != "turnover_on_downs":
        return play_reward(0.0, turnovers=turnovers, turnover_type=turnover_type)
    if (isinstance(start_touchdowns, bool) or isinstance(end_touchdowns, bool)
            or not isinstance(start_touchdowns, int) or not isinstance(end_touchdowns, int)
            or start_touchdowns < 0 or end_touchdowns < start_touchdowns):
        raise ValueError("Touchdown counters must be nonnegative integers and cannot decrease")
    touchdowns = end_touchdowns - start_touchdowns
    if touchdowns:
        end_distance_to_goal = 0.0
    return play_reward(yards_gained(start_distance_to_goal, end_distance_to_goal),
                       touchdowns, turnovers, turnover_type)
