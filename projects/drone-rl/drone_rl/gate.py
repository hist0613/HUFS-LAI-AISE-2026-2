"""이동 게이트의 틈을 앞쪽으로 통과했는지 판정한다."""


class GatePass:
    """접근 방향에서 틈을 통과하면 비행당 한 번만 기록한다."""

    def __init__(self, sim):
        self.sim = sim
        self.right = sim.data.geom("gate_right_wall")
        self.left = sim.data.geom("gate_left_wall")
        self.half_size = sim.model.geom("gate_right_wall").size
        self.x = float(self.right.xpos[0])
        # 진입 구간부터 게이트 벽을 완전히 벗어날 때까지 접촉을 확인한다.
        self.window = float(self.half_size[0]) + 0.35
        self.passed = False
        self._clear = False
        self._in_opening = False

    def update(self, pos):
        """접촉 없이 게이트를 빠져나온 순간에 한 번만 참을 반환한다."""
        if self.passed:
            return False
        x, y, z = pos
        if x < self.x - self.window:
            self._clear = True
            self._in_opening = False
            return False
        if not self._clear:
            return False
        if self.sim._touching:
            self._clear = False
            return False
        if abs(x - self.x) <= self.half_size[0]:
            gap_right = self.right.xpos[1] + self.half_size[1]
            gap_left = self.left.xpos[1] - self.half_size[1]
            within_height = abs(z - self.right.xpos[2]) < self.half_size[2]
            self._clear = self._in_opening = bool(gap_right < y < gap_left and within_height)
        if x >= self.x + self.window:
            self._clear = False
            self.passed = self._in_opening
            return self.passed
        return False
