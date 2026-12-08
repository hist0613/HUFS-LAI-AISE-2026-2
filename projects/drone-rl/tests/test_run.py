"""run.py 시험."""

import pytest

from drone_rl import run
from drone_rl.sim import COURSE_FINISH_X, Sim


def test_returns_result_after_time_limit():
    result = run.run_episode(seed=0, decide="none", seconds=0.5)
    start_x = Sim(0).drone_state["pos"][0]  # 출발 위치는 시드마다 다르다
    assert result.pop("clean_x_m") == result.pop("max_x_m") > start_x  # 판단 없음이면 앞으로 곧장 난다
    assert result.pop("off_road_m") < 1  # 출발할 때는 길 가까이에 있다
    assert result == {"success": False, "finished": False, "collisions": 0, "on_road": True, "time_s": 0.5}


def test_decides_at_most_three_times_per_second():
    lasts = []

    def choose(obs, last):
        lasts.append(last)
        return "brake", {}

    run.run_episode(seed=0, decide=choose, seconds=2)
    assert 2 <= len(lasts) <= 2 * 3
    assert lasts[:2] == ["hold_course", "brake"]  # 판단할 때마다 직전 행동을 함께 받는다


def test_reads_sensors_thirty_times_per_second(monkeypatch):
    read_at = []
    observe = run.observe

    def counting_observe(sim):
        read_at.append(sim.t)
        return observe(sim)

    monkeypatch.setattr(run, "observe", counting_observe)
    run.run_episode(seed=0, decide="none", seconds=1)
    assert read_at[0] == 0  # 출발하기 전에 먼저 본다
    assert len(read_at) == 30


def test_stops_at_the_first_hit_when_asked():
    result = run.run_episode(seed=0, decide="none", seconds=60, stop_at_hit=True)
    assert result["collisions"] == 1  # 판단 없이 곧장 날면 첫 장애물에 부딪힌다
    assert result["time_s"] < 60


@pytest.mark.parametrize("x, y, hits, finished, on_road, success", [
    (COURSE_FINISH_X - 1, 0.0, 0, False, True, False),  # 완주선까지 1 m 남았다
    (COURSE_FINISH_X - 0.05, 3.0, 0, True, True, True),  # 3 m쯤 비켜서 완주선을 넘는 것은 괜찮다
    (COURSE_FINISH_X - 0.05, 5.0, 0, True, False, False),  # 길에서 멀리 벗어난 채 넘는다
    (COURSE_FINISH_X - 0.05, 0.0, 1, True, True, False),  # 부딪힌 적이 있다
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
    assert (result["clean_x_m"] >= COURSE_FINISH_X) is success  # 무사히 완주선까지 가야 성공이다


def test_saves_video(tmp_path):
    path = tmp_path / "flight.mp4"
    run.run_episode(seed=0, decide="none", seconds=0.5, video=str(path))
    assert path.stat().st_size > 0


def test_command_prints_result(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["run.py", "--seed", "1", "--decide", "none", "--seconds", "0.2"])
    run.main()
    assert capsys.readouterr().out.startswith("성공: 아니오, 완주: 아니오, 충돌: 0번, 길: 지킴 (")
