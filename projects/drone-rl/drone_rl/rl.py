"""센서 요약과 직전 행동으로 다음 행동을 고르는 PPO 정책."""

import torch
from torch import nn
from torch.distributions import Categorical

from drone_rl.sensors import MAX_RANGE_M

ACTIONS = ("hold_course", "gap_left", "gap_right", "climb", "brake", "reacquire")
SECTORS = ("far_left", "left", "center", "right", "far_right")
DISTANCES = (
    "path_ahead_m", "free_ahead_above_m", "free_ahead_level_m",
    "free_ahead_below_m", "nearest_obstacle_m",
)
OBS_SIZE = len(SECTORS) + len(DISTANCES) + 5
INPUT_SIZE = OBS_SIZE + len(ACTIONS)


def _features(obs, last):
    target = obs["target"]
    ranges = [obs["sector_range_m"][sector] for sector in SECTORS]
    ranges.extend(obs[key] for key in DISTANCES)
    return torch.tensor([
        *(distance / MAX_RANGE_M for distance in ranges),
        obs["sectors_blocked"] / len(SECTORS),
        float(target["visible"]),
        (target["bearing_deg"] or 0) / 180,
        (target["range_m"] or 0) / MAX_RANGE_M,
        min(target["unseen_for_s"] / 10, 1),
        *(float(last == action) for action in ACTIONS),
    ], dtype=torch.float32)


class Policy(nn.Module):
    def __init__(self):
        super().__init__()
        self.body = nn.Sequential(nn.Linear(INPUT_SIZE, 64), nn.Tanh(), nn.Linear(64, 64), nn.Tanh())
        self.actor = nn.Linear(64, len(ACTIONS))
        self.critic = nn.Linear(64, 1)
        self.critic_body = nn.Sequential(nn.Linear(INPUT_SIZE, 64), nn.Tanh(), nn.Linear(64, 64), nn.Tanh())
        self.register_buffer("config", torch.tensor([0, 0, 0, 2]))

    def distribution(self, features):
        return Categorical(logits=self.actor(self.body(features)))


def load_rl(path):
    """최종 PPO를 불러와 장면과 직전 행동을 받는 판단 함수를 돌려준다."""
    state = torch.load(path, map_location="cpu", weights_only=True)
    model = Policy()
    if not torch.equal(state["config"], model.config):
        raise ValueError("Expected a sensor-only, single-observation policy")
    model.load_state_dict(state)
    model.eval()

    @torch.no_grad()
    def choose(obs, last):
        probs = model.distribution(_features(obs, last)).probs
        return ACTIONS[probs.argmax().item()], dict(zip(ACTIONS, probs.tolist()))

    return choose
