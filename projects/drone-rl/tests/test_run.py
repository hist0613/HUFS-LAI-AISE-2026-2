"""run.py 시험."""

import pytest

from drone_rl import run
from drone_rl.sim import Sim


def test_returns_result_after_time_limit():
    result = run.run_episode(seed=0, decide="none", seconds=0.5)
    start_x = Sim(0).drone_state["pos"][0]  # 출발 위치는 시드마다 다르다
    assert result.pop("max_x_m") > start_x  # 판단 없음이면 앞으로 곧장 난다
    assert result == {"finished": False, "collisions": 0, "time_s": 0.5}


def test_decides_at_most_three_times_per_second(monkeypatch):
    calls = []

    def counting_rule(obs):
        calls.append(obs)
        return "hold_course", 0.0, False

    monkeypatch.setattr(run, "rule", counting_rule)
    run.run_episode(seed=0, decide="rule", seconds=2)
    assert 1 <= len(calls) <= 2 * 3


# 시드 4는 빔 2개가 먼저 나오고(4.9 m까지) 기둥 3개가 11.1 m까지 이어지는 코스다
@pytest.mark.parametrize("x, finished", [(6.0, False), (11.3, True)])
def test_finishes_past_the_last_obstacle(monkeypatch, x, finished):
    class Placed(Sim):
        def __init__(self, seed, **options):
            super().__init__(seed, **options)
            self.data.qpos[self._q] = x  # 드론을 x 위치에 두고 시작한다

    monkeypatch.setattr(run, "Sim", Placed)
    assert run.run_episode(seed=4, decide="none", seconds=0.1)["finished"] is finished


def test_saves_video(tmp_path):
    path = tmp_path / "flight.mp4"
    run.run_episode(seed=0, decide="none", seconds=0.5, video=str(path))
    assert path.stat().st_size > 0


def test_command_prints_result(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["run.py", "--seed", "1", "--decide", "none", "--seconds", "0.2"])
    run.main()
    assert capsys.readouterr().out.startswith("완주: 아니오, 충돌: 0번, 시간: 0.2초")
