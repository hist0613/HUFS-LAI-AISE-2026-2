"""이동 게이트의 통과 범위와 한 번만 인정되는 통과 판정을 확인한다."""

import mujoco
import pytest

from drone_rl.gate import GatePass
from drone_rl.sim import Sim


@pytest.mark.parametrize("y,z,touch,passes", [
    (0, 1.6, False, True),
    (1.3, 1.6, False, False),
    (0, 4.6, False, False),
    (0, 1.6, True, False),
])
def test_gate_pass(y, z, touch, passes):
    sim = Sim(100_000, randomize_obstacles=True)
    gate = GatePass(sim)
    assert not gate.update((gate.x - 1, y, z))
    assert not gate.update((gate.x, y, z))
    sim._touching = {123} if touch else set()
    assert gate.update((gate.x + gate.window + 0.01, y, z)) is passes
    sim._touching.clear()
    assert not gate.update((gate.x + 1, y, z))
    if passes:
        assert not gate.update((gate.x - 1, 0, 1.6))
        assert not gate.update((gate.x, 0, 1.6))
        assert not gate.update((gate.x + 1, 0, 1.6))


def test_gate_tracks_the_moving_opening():
    sim = Sim(100_000, randomize_obstacles=True)
    gate = GatePass(sim)
    sim.data.mocap_pos[sim._gate, 1] += 1.5
    mujoco.mj_forward(sim.model, sim.data)
    assert not gate.update((gate.x - 1, 1.5, 1.6))
    assert not gate.update((gate.x, 1.5, 1.6))
    assert gate.update((gate.x + 1, 1.5, 1.6))
