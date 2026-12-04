"""Import recorded games and pretrain the running DQN without opening Chrome."""

from pathlib import Path

from offline_training import build_offline_replay
from running_dqn import RunningDQN


def main():
    root = Path(__file__).resolve().parent
    data = root / "data"
    demonstrations = data / "running_demonstrations_v2.jsonl"
    dataset = build_offline_replay(data / "retrobowl_frames.jsonl",
                                   data / "retrobowl_plays.jsonl", demonstrations)
    agent = RunningDQN(root / "models" / "running_dqn_v2.pt",
                       data / "running_replay_v2.jsonl", demonstrations,
                       dataset.get("sources"))
    print(f"Recorded plays: {dataset['plays']}; offline transitions: {agent.offline_transitions}; "
          f"training updates: {agent.updates}; offline pretraining updates: {agent.offline_training_updates}.")


if __name__ == "__main__":
    main()
