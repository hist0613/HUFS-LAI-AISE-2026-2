"""run.py 시험. 수찬님의 pilot.act와 pilot.record가 아직 없어서 가짜로 바꿔 끼운다."""

import numpy as np
import pytest

from drone_rl import pilot, run
from drone_rl.sim import Sim

HOVER_N = 3.25  # X2 무게를 모터 4개가 똑같이 나눠 드는 추력


@pytest.fixture(autouse=True)
def fake_pilot(monkeypatch):
    # 모터 4개에 같은 추력을 주면 드론이 제자리에 떠 있는다.
    monkeypatch.setattr(pilot, "act", lambda mv, obs, state: np.full(4, HOVER_N), raising=False)
    monkeypatch.setattr(pilot, "record", lambda sim: np.zeros((48, 64, 3), np.uint8), raising=False)


def test_returns_result_after_time_limit():
    result = run.run_episode(seed=0, decide="none", seconds=0.5)
    start_x = Sim(0).drone_state["pos"][0]  # 출발 위치는 시드마다 다르다
    assert result.pop("max_x_m") == pytest.approx(start_x, abs=0.01)
    assert result == {"finished": False, "collisions": 0, "time_s": 0.5}


def test_decides_at_most_three_times_per_second(monkeypatch):
    calls = []

    def counting_rule(obs):
        calls.append(obs)
        return "hold_course", 0.0, False

    monkeypatch.setattr(run, "rule", counting_rule)
    run.run_episode(seed=0, decide="rule", seconds=2)
    assert 1 <= len(calls) <= 2 * 3


def test_finishes_past_the_finish_beam(monkeypatch):
    class PastFinish(Sim):
        def __init__(self, seed):
            super().__init__(seed)
            self.data.qpos[self._q] = 12.0  # 결승 빔(x = 11.5)을 이미 넘은 곳에 드론을 둔다

    monkeypatch.setattr(run, "Sim", PastFinish)
    result = run.run_episode(seed=0, decide="none", seconds=10)
    assert result["finished"] is True and result["time_s"] == 0.0


def test_saves_video(tmp_path):
    path = tmp_path / "flight.mp4"
    run.run_episode(seed=0, decide="none", seconds=0.5, video=str(path))
    assert path.stat().st_size > 0


def test_command_prints_result(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["run.py", "--seed", "1", "--decide", "none", "--seconds", "0.2"])
    run.main()
    assert capsys.readouterr().out.startswith("완주: 아니오, 충돌: 0번, 시간: 0.2초")
