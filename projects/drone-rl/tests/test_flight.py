from types import SimpleNamespace

import numpy as np
import pytest

from drone_rl import flight as rl


@pytest.mark.parametrize("start, end, y, hits, reward, ending", [
    (1.0, 1.2, 0.0, 0, 0.19, None),
    (1.0, 0.8, 0.0, 0, -0.01, None),
    (1.0, 1.2, 2.6, 0, -9.81, "off_road"),
    (24.9, 25.0, 0.0, 0, 10.09, "finished"),
    (24.9, 25.0, 0.0, 1, -9.91, "collision"),
    (1.0, 1.2, 0.0, 0, -4.81, "timeout"),
])
def test_step_reward(monkeypatch, start, end, y, hits, reward, ending):
    target = SimpleNamespace(xpos=(0, 0, 0))
    sim = SimpleNamespace(
        t=0.0, drone_state={"pos": (start, 0, 0)}, collisions=0, model=None,
        data=SimpleNamespace(body=lambda name: target),
    )

    def step(ctrl):
        sim.t += 1 / rl.DECISIONS_PER_S
        sim.drone_state = {"pos": (end, y, 0)}
        sim.collisions = hits

    sim.step = step
    monkeypatch.setattr(rl, "Sim", lambda *args, **kwargs: sim)
    monkeypatch.setattr(rl, "Pilot", lambda model: SimpleNamespace(act=lambda *args: None))
    monkeypatch.setattr(rl, "observe", lambda sim: {})
    monkeypatch.setattr(rl, "GatePass", lambda sim: SimpleNamespace(update=lambda pos: False))
    deadline = 0.1 if ending == "timeout" else 60.0
    flight = rl._Flight(100_000, deadline)
    points, reason = flight.step("hold_course")
    assert points == pytest.approx(reward)
    assert reason == ending


def test_near_gate_start_uses_relative_deadline():
    flight = rl._Flight(100_000, 0.01, near_gate_rng=np.random.default_rng(0))
    assert flight.near_gate
    assert 24 < flight.start_time < 32
    assert 1.6 < flight.sim._gate_x - flight.max_x <= 4.81
    _, ending = flight.step("hold_course")
    assert ending == "timeout"
    assert flight.sim.t - flight.start_time == pytest.approx(0.01, abs=0.0021)
