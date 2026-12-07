from pathlib import Path

import torch

from drone_rl.rl import load_rl
from drone_rl.train_ppo import _advantages, train


def test_episode_boundary_discards_future_value():
    result = _advantages([2, 10], torch.zeros(2), ["timeout", "finished"], 99)
    torch.testing.assert_close(result, torch.tensor([2.0, 10.0]))


def test_continue_and_load_checkpoint(tmp_path):
    start = Path(__file__).resolve().parents[1] / "models" / "ppo-final.pt"
    out = tmp_path / "policy.pt"
    model = train(16, 33, 2.5e-5, out, initial_policy=start, checkpoint_every=8)
    original = torch.load(start, weights_only=True)
    assert not torch.equal(model.actor.weight, original["actor.weight"])
    assert callable(load_rl(tmp_path / "policy-step-00008.pt"))
