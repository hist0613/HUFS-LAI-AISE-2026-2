"""collect.py 시험."""

import json
import sys
from collections import Counter
from multiprocessing.pool import ThreadPool

import pytest

from drone_rl import collect
from drone_rl.judge import certain
from drone_rl.sensors import observe
from drone_rl.sim import Sim


def test_driver_flies_while_teacher_answers():
    obs, rows = observe(Sim(0)), []
    choose = collect.note_down(teacher=lambda obs, last: certain("climb"),
                               driver=lambda obs, last: certain("brake"), seed=1, rows=rows)
    flown = Counter(choose(obs, "gap_left")[0] for _ in range(3000))
    assert 900 < len(rows) < 1100  # 셋 중 하나꼴로 적는다
    assert all(row["gold"]["maneuver"]["probabilities"] == certain("climb")[1] for row in rows)
    assert rows[0]["state"]["last_maneuver"] == "gap_left"
    assert 2400 < flown["brake"] < 2800  # 나는 쪽은 driver이고, 열에 하나쯤은 일부러 엉뚱하게 난다
    assert len(flown) == 6


def test_a_third_of_the_problems_hold_course(monkeypatch, tmp_path):
    def fly(job):
        return [{"seed": job[2], "gold": {"maneuver": {"probabilities": certain(mv)[1]}}}
                for mv in ["hold_course"] * 9 + ["climb"]]

    out = tmp_path / "data" / "rule.jsonl"
    monkeypatch.setattr(collect, "Pool", ThreadPool)
    monkeypatch.setattr(collect, "fly", fly)
    monkeypatch.setattr(sys, "argv", ["collect", "rule", str(out), "--scenes", "30"])
    collect.main()
    answers = [json.loads(line)["gold"]["maneuver"]["probabilities"] for line in out.read_text("utf-8").splitlines()]
    assert Counter(max(probs, key=probs.get) for probs in answers) == {"hold_course": 10, "climb": 20}


@pytest.mark.parametrize("teacher", ["none", "laya"])
def test_only_rule_and_rl_can_teach(monkeypatch, tmp_path, teacher):
    def fly(job):
        raise AssertionError("날리기 전에 거부해야 한다")

    monkeypatch.setattr(collect, "Pool", ThreadPool)
    monkeypatch.setattr(collect, "fly", fly)
    monkeypatch.setattr(sys, "argv", ["collect", teacher, str(tmp_path / "data" / "out.jsonl")])
    with pytest.raises(SystemExit):
        collect.main()
    assert not (tmp_path / "data").exists()


def test_sharpen_keeps_the_order_of_moves():
    probs = {"hold_course": 0.26, "climb": 0.23, "brake": 0.2, "gap_left": 0.11, "gap_right": 0.1, "reacquire": 0.1}
    sharp = collect.sharpen(probs)
    assert sorted(sharp, key=sharp.get) == sorted(probs, key=probs.get)
    assert abs(sum(sharp.values()) - 1) < 1e-9
    assert sharp["hold_course"] > 0.7  # 0.26과 0.23의 차이가 10제곱으로 벌어진다
