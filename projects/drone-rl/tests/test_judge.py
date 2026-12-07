"""judge.py 시험. Laya는 커서 진짜로 불러오지 않고 가짜로 바꿔 둔다."""

import sys
from types import SimpleNamespace

import pytest

from drone_rl import judge
from drone_rl.judge import MANEUVERS, load_decider
from drone_rl.rule import rule
from drone_rl.sensors import observe
from drone_rl.sim import Sim


@pytest.fixture(scope="module")
def obs():
    return observe(Sim(0))


def test_rule_is_certain_of_its_choice(obs):
    mv, probs = load_decider("rule")(obs, "hold_course")
    assert mv == rule(obs)[0]
    assert tuple(probs) == MANEUVERS
    assert probs[mv] == sum(probs.values()) == 1


def test_rl_is_the_shipped_ppo_with_the_same_maneuver_names(obs):
    mv, probs = load_decider("rl")(obs, "hold_course")
    assert tuple(probs) == MANEUVERS  # Laya는 이 이름 그대로 연습생의 답을 배운다
    assert sum(probs.values()) == pytest.approx(1)
    assert mv == max(probs, key=probs.get)


def test_taught_laya_gets_the_scene_and_the_last_maneuver(obs, monkeypatch, tmp_path):
    loaded, asked = [], []

    def predict(state, questions):
        asked.append((state, list(questions)))
        return {"answers": {"maneuver": {"choice": "climb", "probabilities": {"climb": 0.7, "brake": 0.3}}}}

    def load(path):
        loaded.append(path)
        return SimpleNamespace(predict=predict)

    monkeypatch.setitem(sys.modules, "laya", SimpleNamespace(load=load))
    monkeypatch.setattr(judge, "MODELS", tmp_path)
    (tmp_path / "laya-rl").mkdir()
    assert load_decider("laya-rl")(obs, "gap_left") == ("climb", {"climb": 0.7, "brake": 0.3})
    assert loaded == [str(tmp_path / "laya-rl")]
    state, questions = asked[0]
    assert questions == ["maneuver"]
    assert state["last_maneuver"] == "gap_left"
    assert state["path_ahead_m"] == round(obs["path_ahead_m"], 2)


def test_unknown_name_and_missing_model_are_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(judge, "MODELS", tmp_path)
    with pytest.raises(ValueError):
        load_decider("human")
    with pytest.raises(FileNotFoundError):
        load_decider("laya-rule")
