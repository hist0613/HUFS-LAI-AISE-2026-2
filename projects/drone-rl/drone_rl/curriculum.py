"""학습용 비행을 이동 게이트 근처에서 시작한다."""

import math

import mujoco
import numpy as np

from drone_rl.sim import _SWEEPER_ANGULAR_SPEED, _SWEEPER_HALF_LENGTH

# 드론 충돌 영역의 반폭(약 0.31 m)에 빔 반폭과 여유 거리를 더한다.
_SWEEPER_CLEARANCE_M = 0.31 + 0.14 + 0.15


def _sweeper_hits_within(sim, xy, seconds):
    """주어진 시간 안에 회전 빔이 xy 위치의 드론에 닿는지 확인한다."""
    offset = np.asarray(xy) - sim.data.body("sweeper").xpos[:2]
    for tau in np.arange(0.0, seconds + 1e-9, 0.02):
        angle = sim._sweeper_phase + _SWEEPER_ANGULAR_SPEED * (sim.t + tau)
        along = offset[0] * math.cos(angle) + offset[1] * math.sin(angle)
        across = -offset[0] * math.sin(angle) + offset[1] * math.cos(angle)
        gap = math.hypot(max(abs(along) - _SWEEPER_HALF_LENGTH, 0.0), max(abs(across) - 0.14, 0.0))
        if gap < _SWEEPER_CLEARANCE_M:
            return True
    return False


def start_near_gate(sim, rng, safe_seconds=1.5):
    """게이트 앞에서 드론이 회피할 공간을 확보한 뒤 비행을 시작한다."""
    position = sim.data.qpos[sim._q:sim._q + 3]
    original_x, original_y, original_z = position.copy()
    velocity = sim.data.qvel[sim._v:sim._v + 3]
    original_time = sim.t
    # 24초 이후에는 가장 늦게 움직이는 게이트도 이동 중이다. 시작 시각을 뽑아 게이트 위상을 바꾼다.
    dt = sim.model.opt.timestep
    sim.data.time = round(rng.uniform(24, 32) / dt) * dt
    sim._move_course()
    side = rng.uniform(-0.6, 0.6)
    bodies = sim.model.geom_bodyid
    candidates = ((2.6, side), (3.2, -side), (1.7, side),
                  (2.6, 1.4), (2.6, -1.4), (4.8, 0.0))
    for distance, y in candidates:
        position[:2] = sim._gate_x - distance, y
        mujoco.mj_forward(sim.model, sim.data)
        if any(sim._drone in (bodies[c.geom1], bodies[c.geom2]) for c in sim.data.contact):
            continue
        if safe_seconds > 0 and _sweeper_hits_within(sim, position[:2], safe_seconds):
            continue
        return True
    position[:] = original_x, original_y, original_z
    velocity[:] = 0.0
    sim.data.time = original_time
    sim._move_course()
    mujoco.mj_forward(sim.model, sim.data)
    return False
