import numpy as np

from drone_rl.curriculum import start_near_gate
from drone_rl.gate import GatePass
from drone_rl.pilot import Pilot
from drone_rl.run import DECISIONS_PER_S, SENSORS_PER_S
from drone_rl.sensors import observe
from drone_rl.sim import COURSE_FINISH_X, Sim

TRAIN_ROAD_HALF_M = 2.5
DECISION_COST = 0.01


class _Flight:
    def __init__(self, seed, seconds, near_gate_rng=None):
        self.sim = Sim(seed, randomize_obstacles=True)
        self.near_gate = near_gate_rng is not None and start_near_gate(self.sim, near_gate_rng)
        self.start_time = self.sim.t
        self.deadline = self.start_time + (min(seconds, 20.0) if self.near_gate else seconds)
        self.pilot = Pilot(self.sim.model)
        self.gate = GatePass(self.sim)
        self.off_road_m = 0.0
        self.last = "hold_course"
        self.next_decide_s = self.start_time
        self.next_sense_s = self.start_time + 1 / SENSORS_PER_S
        self.decisions = 0
        self.max_x = float(self.sim.drone_state["pos"][0])
        self.road_x, self.road_y = [], []
        self.obs = observe(self.sim)

    def step(self, action):
        """판단 한 번에 해당하는 시간만큼 비행하고 보상과 종료 사유를 반환한다."""
        self.last = action
        self.decisions += 1
        car_x, car_y = self.sim.data.body("target").xpos[:2]
        self.road_x.append(car_x)
        self.road_y.append(car_y)
        self.next_decide_s += 1 / DECISIONS_PER_S
        stop_at = min(self.deadline, self.next_decide_s)
        previous_max_x = self.max_x
        crossing_reward = 0.0
        ending = None
        while self.sim.t < stop_at:
            self.sim.step(self.pilot.act(action, self.obs, self.sim.drone_state))
            position = self.sim.drone_state["pos"]
            x, y = position[:2]
            if self.gate.update(position):
                crossing_reward = 10
            self.max_x = max(self.max_x, float(x))
            offset = float(abs(y - np.interp(x, self.road_x, self.road_y)))
            self.off_road_m = max(self.off_road_m, offset)
            if self.sim.collisions:
                ending = "collision"
            elif offset > TRAIN_ROAD_HALF_M:
                ending = "off_road"
            if ending is None and self.max_x >= COURSE_FINISH_X:
                ending = "finished"
            if ending:
                break
            if self.next_sense_s <= self.sim.t < self.deadline:
                self.obs = observe(self.sim)
                self.next_sense_s += 1 / SENSORS_PER_S

        reward = self.max_x - previous_max_x - DECISION_COST + crossing_reward
        if ending in ("collision", "off_road"):
            return reward - 10, ending
        if ending == "finished":
            return reward + 10, ending
        if self.sim.t >= self.deadline:
            return reward - 5, "timeout"
        return reward, None
