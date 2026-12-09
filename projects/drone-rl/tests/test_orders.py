"""experiments/의 말 지시 문제집 시험. 모델 없이 가짜 문제집에 지시를 붙여 본다."""

import json
import sys
from collections import Counter

from experiments import order_data
from experiments.orders import BAN_MOVES, SEEN, UNSEEN, ban_label, do_label, is_korean, obeyed

MEANING = {s: key for key, phrases in SEEN.items() for s in phrases}  # 공부 문장 -> (지시 종류, 행동)
CLIMB = {"hold_course": 0.2, "gap_left": 0.1, "gap_right": 0.05, "climb": 0.5, "brake": 0.1, "reacquire": 0.05}
HOLD = {"hold_course": 0.6, "gap_left": 0.1, "gap_right": 0.2, "climb": 0.05, "brake": 0.05, "reacquire": 0.0}


def test_half_the_bans_forbid_another_move_and_keep_the_teachers_first_choice(monkeypatch, tmp_path):
    src, out = tmp_path / "rl_sharp.jsonl", tmp_path / "order2.jsonl"
    src.write_text("".join(json.dumps({"seed": i, "state": {"path_ahead_m": 1.0},  # 1순위가 climb, hold_course인 장면
                                       "gold": {"maneuver": {"probabilities": (CLIMB, HOLD)[i % 2]}}}) + "\n"
                           for i in range(1000)), "utf-8")
    monkeypatch.setattr(sys, "argv", ["order_data", str(src), str(out)])
    order_data.main()
    rows = [json.loads(line) for line in out.read_text("utf-8").splitlines()]
    orders = [MEANING[row["state"]["operator_order"]] if "operator_order" in row["state"] else ("plain", None)
              for row in rows]  # 공부 문장이 아니면 KeyError가 난다
    count = Counter(kind for kind, _ in orders)
    assert 450 < count["plain"] < 550 and 200 < count["ban"] < 300 and 200 < count["do"] < 300  # 절반, 1/4, 1/4
    unrelated = 0
    for row, (kind, move) in zip(rows, orders):
        teacher, label = (CLIMB, HOLD)[row["seed"] % 2], row["gold"]["maneuver"]["probabilities"]
        top = max(teacher, key=teacher.get)
        if kind == "plain":
            assert label == teacher
        elif kind == "do":
            assert move != top and max(label, key=label.get) == move  # 1순위가 아닌 행동을 시킨다
        elif move == max(BAN_MOVES, key=teacher.get):  # 맞는 금지: 1순위를 금지할 수 있으면 1순위를 금지한다
            assert label[move] == 0 and (top not in BAN_MOVES or max(label, key=label.get) != top)
        else:  # 관계없는 금지: 1순위가 아닌 행동을 금지하니 정답의 1순위는 그대로다
            unrelated += 1
            assert move != top and label[move] == 0 and max(label, key=label.get) == top
    assert 0.4 < unrelated / count["ban"] < 0.6


def test_labels_and_sentences():
    label = ban_label(CLIMB, "climb")
    assert label["climb"] == 0 and max(label, key=label.get) == "hold_course" and abs(sum(label.values()) - 1) < 1e-9
    assert ban_label({"climb": 1.0, "brake": 0.0}, "climb") is None  # 남는 행동이 없으면 지시를 붙이지 않는다
    label = do_label(CLIMB, "brake")
    assert max(label, key=label.get) == "brake" and abs(sum(label.values()) - 1) < 1e-9
    assert not set(MEANING) & {s for phrases in UNSEEN.values() for s in phrases}  # 시험 문장은 공부에 안 나온다
    assert is_korean("좌측 금지.") and not is_korean("Halt.")
    assert all(len(ph) == 4 and sum(map(is_korean, ph)) == 2 for ph in [*SEEN.values(), *UNSEEN.values()])  # order_control은 언어마다 하나씩 뽑는다


def test_obeyed_scores_no_order_do_ban_and_unrelated_ban():
    assert obeyed(None, None, "climb", "climb") and not obeyed(None, None, "climb", "brake")  # 지시가 없으면 1순위를 고른다
    assert obeyed("do", "brake", "climb", "brake") and not obeyed("do", "brake", "climb", "climb")
    assert obeyed("ban", "climb", "climb", "hold_course") and not obeyed("ban", "climb", "climb", "climb")  # 1순위를 피한다
    assert obeyed("ban", "gap_left", "climb", "climb") and not obeyed("ban", "gap_left", "climb", "hold_course")  # 관계없는 금지는 1순위를 그대로 고른다
