import argparse
from pathlib import Path

import numpy as np
import torch
from torch import nn

from drone_rl.flight import _Flight
from drone_rl.rl import ACTIONS, Policy, _features


def _advantages(rewards, values, endings, next_value):
    """GAE를 계산할 때 비행이 끝난 시점 이후의 가치는 더하지 않는다."""
    advantages = torch.empty_like(values)
    advantage = 0.0
    for i in reversed(range(len(rewards))):
        continuation = 0.0 if endings[i] else 1.0
        delta = rewards[i] + 0.99 * continuation * next_value - values[i]
        advantage = delta + 0.99 * 0.95 * continuation * advantage
        advantages[i] = advantage
        next_value = values[i]
    return advantages



def _update(policy, optimizer, records, next_value, minibatch, target_kl):
    features, actions, old_log_probs, values, rewards, endings = zip(*records)
    features, actions, old_log_probs, values = map(torch.stack, (features, actions, old_log_probs, values))
    advantages = _advantages(rewards, values, endings, next_value)
    returns = advantages + values
    advantages = (advantages - advantages.mean()) / (advantages.std(unbiased=False) + 1e-8)
    for _ in range(4):
        for batch in torch.randperm(len(records)).split(minibatch):
            dist = policy.distribution(features[batch])
            estimates = policy.critic(policy.critic_body(features[batch])).squeeze(-1)
            log_probs = dist.log_prob(actions[batch])
            # 최종 모델 학습과 같은 방식으로 확률 하한을 적용한다.
            ratio = (log_probs.exp().clamp_min(1e-12).log() - old_log_probs[batch]).exp()
            log_ratio = log_probs - old_log_probs[batch]
            if ((log_ratio.exp() - 1) - log_ratio).mean().item() > target_kl:
                return
            gains = ratio * advantages[batch]
            clipped_gains = ratio.clamp(0.8, 1.2) * advantages[batch]
            actor_loss = -torch.minimum(gains, clipped_gains).mean()
            critic_loss = (estimates - returns[batch]).square().mean()
            loss = actor_loss + 0.5 * critic_loss - 0.01 * dist.entropy().mean()
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_([*policy.body.parameters(), *policy.actor.parameters()], 0.5)
            nn.utils.clip_grad_norm_([*policy.critic_body.parameters(), *policy.critic.parameters()], 0.5)
            optimizer.step()


def train(steps, seed, lr, output, *, initial_policy=None, checkpoint_every=10000):
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    starts = np.random.default_rng([seed, 1])
    model = Policy()
    if initial_policy:
        model.load_state_dict(torch.load(initial_policy, map_location="cpu", weights_only=True))
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)

    def new_flight():
        near = starts if starts.random() < 0.5 else None
        return _Flight(int(rng.integers(100000, 2**32)), 60, near_gate_rng=near)

    flight = new_flight()
    completed = 0
    while completed < steps:
        rollout = min(4096, steps - completed, checkpoint_every - completed % checkpoint_every)
        records = []
        for _ in range(rollout):
            features = _features(flight.obs, flight.last)
            with torch.no_grad():
                dist = model.distribution(features)
                value = model.critic(model.critic_body(features)).squeeze(-1)
                action = dist.sample()
                log_prob = dist.log_prob(action)
            reward, ending = flight.step(ACTIONS[action.item()])
            records.append((features, action, log_prob, value, reward, ending))
            if ending:
                flight = new_flight()
        with torch.no_grad():
            next_value = model.critic(model.critic_body(_features(flight.obs, flight.last))).squeeze(-1)
        for group in optimizer.param_groups:
            group["lr"] = lr * (1 - completed / steps)
        _update(model, optimizer, records, next_value, 512, 0.02)
        completed += rollout
        if completed % checkpoint_every == 0:
            snapshot = output.with_name(f"{output.stem}-step-{completed:05d}{output.suffix}")
            torch.save(model.state_dict(), snapshot)
    torch.save(model.state_dict(), output)
    return model


def main():
    parser = argparse.ArgumentParser(description="Train the sensor-only PPO maneuver policy")
    parser.add_argument("--steps", type=int, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--lr", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--initial-policy", type=Path)
    args = parser.parse_args()
    if args.steps < 2 or args.seed < 0 or not np.isfinite(args.lr) or args.lr <= 0:
        parser.error("Expected steps >= 2, seed >= 0 and a finite positive learning rate")
    torch.set_num_threads(1)
    train(args.steps, args.seed, args.lr, args.output, initial_policy=args.initial_policy)


if __name__ == "__main__":
    main()
