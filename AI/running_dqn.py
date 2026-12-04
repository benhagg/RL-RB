"""Small CPU DQN for choosing running-back taps from live game observations."""

from collections import deque
from dataclasses import asdict, dataclass
import json
import random
from pathlib import Path

import torch
from torch import nn


ACTIONS = ("wait", "w", "a", "s", "d")
OFFENSE_SLOTS = 10
DEFENSE_SLOTS = 11
ROLE_CLASSES = ("QB", "RB", "TE", "WR", "OL", "DEF", "UNKNOWN")
POSITION_CLASSES = 13
ANIMATION_CLASSES = 16
PLAYER_FEATURES = 1 + 4 + len(ROLE_CLASSES) + POSITION_CLASSES + ANIMATION_CLASSES
STATE_SIZE = 44 + (OFFENSE_SLOTS + DEFENSE_SLOTS) * PLAYER_FEATURES
GAMMA = 0.98
BATCH_SIZE = 32
REPLAY_LIMIT = 50_000


def _clamp(value, scale):
    try:
        value = float(value) / scale
    except (TypeError, ValueError):
        value = 0.0
    return max(-1.0, min(1.0, value))


def encode_state(observation):
    """Encode the runner, context, every teammate and every defender."""
    runner = observation.get("runner") or {}
    game = observation.get("game") or {}
    direction = -1.0 if game.get("drive_direction") == -1 else 1.0
    features = [
        _clamp(runner.get("x"), 2600), _clamp(runner.get("y"), 540),
        _clamp(runner.get("vx"), 600), _clamp(runner.get("vy"), 600),
        _clamp(game.get("down"), 6), _clamp(game.get("yards_to_go"), 20),
        _clamp(game.get("distance_to_goal"), 100), direction,
    ]
    rx, ry = float(runner.get("x", 0) or 0), float(runner.get("y", 0) or 0)
    runner_vx, runner_vy = float(runner.get("vx", 0) or 0), float(runner.get("vy", 0) or 0)

    def category(value, count):
        result = [0.0] * count
        try:
            index = int(value)
        except (TypeError, ValueError):
            return result
        if 0 <= index < count:
            result[index] = 1.0
        return result

    def role_code(player, side):
        role = player.get("role")
        if role not in ROLE_CLASSES:
            role = "DEF" if side == "defense" else "UNKNOWN"
        return category(ROLE_CLASSES.index(role), len(ROLE_CLASSES))

    def describe(player, side):
        dx = (float(player.get("x", 0) or 0) - rx) * direction
        dy = float(player.get("y", 0) or 0) - ry
        dvx = (float(player.get("vx", 0) or 0) - runner_vx) * direction
        dvy = float(player.get("vy", 0) or 0) - runner_vy
        return [1.0, _clamp(dx, 400), _clamp(dy, 240),
                _clamp(dvx, 800), _clamp(dvy, 800),
                *role_code(player, side),
                *category(player.get("position_code"), POSITION_CLASSES),
                *category(player.get("gmlanim"), ANIMATION_CLASSES)]

    features.extend(role_code(runner, "offense"))
    features.extend(category(runner.get("position_code"), POSITION_CLASSES))
    features.extend(category(runner.get("gmlanim"), ANIMATION_CLASSES))
    for key, side, limit in (("teammates", "offense", OFFENSE_SLOTS),
                             ("defenders", "defense", DEFENSE_SLOTS)):
        players = observation.get(key) or []
        def slot_key(player):
            try:
                position = float(player.get("position_code"))
            except (TypeError, ValueError):
                position = 99.0
            try:
                identity = float(player.get("id"))
            except (TypeError, ValueError):
                identity = 0.0
            return position, identity

        players = sorted(players, key=slot_key)[:limit]
        for player in players:
            features.extend(describe(player, side))
        features.extend([0.0] * ((limit - len(players)) * PLAYER_FEATURES))
    return features


class QNetwork(nn.Module):
    def __init__(self):
        super().__init__()
        self.layers = nn.Sequential(
            nn.Linear(STATE_SIZE, 64), nn.ReLU(),
            nn.Linear(64, 64), nn.ReLU(),
            nn.Linear(64, len(ACTIONS)),
        )

    def forward(self, state):
        return self.layers(state)


@dataclass
class Transition:
    state: list[float]
    action: int
    reward: float
    next_state: list[float]
    done: bool


class RunningDQN:
    """DQN policy and replay store. All inference and training run on CPU."""

    def __init__(self, model_path: Path, replay_path: Path, demonstration_path: Path,
                 demonstration_sources=None, network_class=QNetwork, state_size=STATE_SIZE,
                 model_kind="v2"):
        self.model_path = Path(model_path)
        self.replay_path = Path(replay_path)
        self.demonstration_path = Path(demonstration_path)
        self.demonstration_sources = demonstration_sources
        self.state_size = state_size
        self.model_kind = model_kind
        self.model = network_class().to("cpu")
        self.target = network_class().to("cpu")
        self.target.load_state_dict(self.model.state_dict())
        self.optimizer = torch.optim.Adam(self.model.parameters(), lr=0.001)
        self.memory = deque(maxlen=REPLAY_LIMIT)
        self.steps = 0
        self.updates = 0
        self.epsilon = 0.10
        self.exploration_start = 0.10
        self.offline_transitions = 0
        self.offline_training_updates = 0
        self.saved_demonstration_sources = None
        self.online_plays = 0
        self._load()
        if self.replay_path.exists():
            with self.replay_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        self.online_plays += json.loads(line).get("done") is True
                    except (json.JSONDecodeError, AttributeError):
                        continue

    def _load(self):
        if self.model_path.exists():
            try:
                checkpoint = torch.load(self.model_path, map_location="cpu", weights_only=True)
                self.model.load_state_dict(checkpoint["model"])
                self.target.load_state_dict(self.model.state_dict())
                self.steps = int(checkpoint.get("steps", 0))
                self.updates = int(checkpoint.get("updates", 0))
                self.offline_training_updates = int(checkpoint.get("offline_training_updates", 0))
                self.saved_demonstration_sources = checkpoint.get("demonstration_sources")
            except (OSError, RuntimeError, KeyError, ValueError, TypeError):
                print("Running-agent checkpoint could not be loaded; starting fresh.")
        self.offline_transitions = self._load_replay(self.demonstration_path)
        self._load_replay(self.replay_path)
        if self.offline_transitions >= BATCH_SIZE:
            if self.saved_demonstration_sources != self.demonstration_sources:
                self._pretrain()
            elif not self.offline_training_updates:
                self.offline_training_updates = min(300, max(100, self.offline_transitions))
        self.epsilon = max(0.05, self.exploration_start - 0.05 * self.steps / 1000)

    def _load_replay(self, path):
        loaded = 0
        if Path(path).exists():
            try:
                with Path(path).open("r", encoding="utf-8") as handle:
                    rows = deque(handle, maxlen=REPLAY_LIMIT)
                for line in rows:
                    item = json.loads(line)
                    transition = Transition(**item)
                    if len(transition.state) != self.state_size or len(transition.next_state) != self.state_size:
                        continue
                    self.memory.append(transition)
                    loaded += 1
            except (OSError, json.JSONDecodeError, TypeError, KeyError):
                print(f"Replay data could not be loaded from {path}.")
        return loaded

    def refresh_demonstrations(self, demonstration_sources):
        """Reload newly recorded offline examples and train once for the new dataset."""
        if demonstration_sources == self.demonstration_sources:
            return 0
        self.demonstration_sources = demonstration_sources
        self.memory.clear()
        self.offline_transitions = self._load_replay(self.demonstration_path)
        self._load_replay(self.replay_path)
        if self.offline_transitions < BATCH_SIZE:
            return 0
        return self._pretrain()

    def _pretrain(self):
        update_count = min(300, max(100, self.offline_transitions))
        for _ in range(update_count):
            self.learn_batch()
        self.offline_training_updates = update_count
        self.saved_demonstration_sources = self.demonstration_sources
        self.save()
        print(f"Pretrained running DQN on {self.offline_transitions} recorded transitions ({update_count} updates).")
        return update_count

    def choose_action(self, state):
        self.epsilon = max(0.05, self.exploration_start - 0.05 * self.steps / 1000)
        self.steps += 1
        if random.random() < self.epsilon:
            return random.randrange(len(ACTIONS))
        with torch.no_grad():
            values = self.model(torch.tensor([state], dtype=torch.float32))[0]
        return int(torch.argmax(values).item())

    def remember_episode(self, transitions, reward):
        if not transitions:
            return 0
        transitions[-1].reward += float(reward)
        transitions[-1].done = True
        self.replay_path.parent.mkdir(parents=True, exist_ok=True)
        with self.replay_path.open("a", encoding="utf-8", newline="\n") as handle:
            for item in transitions:
                self.memory.append(item)
                handle.write(json.dumps(asdict(item), separators=(",", ":")) + "\n")
        self.online_plays += 1
        # A few gradient updates per completed play, using randomly sampled prior plays too.
        update_attempts = min(20, max(1, len(transitions)))
        updates = 0
        for _ in range(update_attempts):
            if len(self.memory) >= BATCH_SIZE:
                self.learn_batch()
                updates += 1
        self.save()
        return updates

    def learn_batch(self):
        batch = random.sample(self.memory, BATCH_SIZE)
        states = torch.tensor([t.state for t in batch], dtype=torch.float32)
        actions = torch.tensor([t.action for t in batch], dtype=torch.int64).unsqueeze(1)
        rewards = torch.tensor([t.reward for t in batch], dtype=torch.float32)
        next_states = torch.tensor([t.next_state for t in batch], dtype=torch.float32)
        dones = torch.tensor([t.done for t in batch], dtype=torch.float32)
        predicted = self.model(states).gather(1, actions).squeeze(1)
        with torch.no_grad():
            target = rewards + GAMMA * (1.0 - dones) * self.target(next_states).max(1).values
        loss = nn.functional.smooth_l1_loss(predicted, target)
        self.optimizer.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(self.model.parameters(), 10.0)
        self.optimizer.step()
        self.updates += 1
        if self.updates % 100 == 0:
            self.target.load_state_dict(self.model.state_dict())

    def save(self):
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        torch.save({"model": self.model.state_dict(), "steps": self.steps,
                    "updates": self.updates,
                    "model_kind": self.model_kind,
                    "offline_training_updates": self.offline_training_updates,
                    "demonstration_sources": self.saved_demonstration_sources}, self.model_path)
