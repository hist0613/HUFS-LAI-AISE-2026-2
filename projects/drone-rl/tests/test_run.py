"""run.py 시험."""

import pytest

from drone_rl import run
from drone_rl.sim import Sim


def test_returns_result_after_time_limit():
    result = run.run_episode(seed=0, decide="none", seconds=0.5)
    start_x = Sim(0).drone_state["pos"][0]  # 출발 위치는 시드마다 다르다
    assert result.pop("max_x_m") > start_x  # 판단 없음이면 앞으로 곧장 난다
    assert result.pop("off_road_m") < 1  # 출발할 때는 길 가까이에 있다
    assert result == {"success": False, "finished": False, "collisions": 0, "on_road": True, "time_s": 0.5}


def test_decides_at_most_three_times_per_second(monkeypatch):
    calls = []

    def counting_rule(obs):
        calls.append(obs)
        return "hold_course", 0.0, False

    monkeypatch.setattr(run, "rule", counting_rule)
    run.run_episode(seed=0, decide="rule", seconds=2)
    assert 1 <= len(calls) <= 2 * 3


# 시드 4는 빔 2개가 먼저 나오고(4.9 m까지) 기둥 3개가 11.1 m까지 이어지는 코스다
@pytest.mark.parametrize("x, y, hits, finished, on_road, success", [
    (6.0, 0.0, 0, False, True, False),  # 앞에 장애물이 남았다
    (11.1, 3.0, 0, True, True, True),  # 3 m쯤 비켜서 맨 끝 기둥을 지나는 것은 괜찮다
    (11.1, 5.0, 0, True, False, False),  # 길에서 멀리 벗어난 채 지난다
    (11.1, 0.0, 1, True, True, False),  # 부딪힌 적이 있다
])
def test_succeeds_only_when_finished_on_the_road_without_hits(
        monkeypatch, x, y, hits, finished, on_road, success):
    class Placed(Sim):
        def __init__(self, seed, **options):
            super().__init__(seed, **options)
            self.data.qpos[self._q:self._q + 2] = x, y  # 드론이 이 위치에서
            self.data.qvel[self._v] = 1.0  # 앞으로 날던 중에 시작한다
            self.collisions = hits

    monkeypatch.setattr(run, "Sim", Placed)
    result = run.run_episode(seed=4, decide="none", seconds=0.1)
    assert (result["finished"], result["on_road"], result["success"]) == (finished, on_road, success)
    assert result["off_road_m"] == pytest.approx(y, abs=0.1)  # 차는 아직 y가 0인 출발 지점에 있다


def test_saves_video(tmp_path):
    path = tmp_path / "flight.mp4"
    run.run_episode(seed=0, decide="none", seconds=0.5, video=str(path))
    assert path.stat().st_size > 0


def test_command_prints_result(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["run.py", "--seed", "1", "--decide", "none", "--seconds", "0.2"])
    run.main()
    assert capsys.readouterr().out.startswith("성공: 아니오, 완주: 아니오, 충돌: 0번, 길: 지킴 (")
