from pathlib import Path

import pytest

from drone_rl.rl import ACTIONS, load_rl
from drone_rl.sensors import observe
from drone_rl.sim import Sim


def test_shipped_checkpoint_returns_six_action_probabilities():
    checkpoint = Path(__file__).resolve().parents[1] / "models" / "ppo-final.pt"
    choose = load_rl(checkpoint)
    obs = observe(Sim(100000, randomize_obstacles=True))
    action, probs = choose(obs, "hold_course")
    assert tuple(probs) == ACTIONS
    assert sum(probs.values()) == pytest.approx(1)
    assert action == max(probs, key=probs.get)
