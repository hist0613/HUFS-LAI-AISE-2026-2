"""문제집 장면 절반에 말로 하는 지시를 붙인다. 붙인 것의 반은 '하지 마', 반은 '해'이고, 나머지 절반은 그대로 둔다.

'하지 마'의 절반은 1순위가 아닌 다른 행동을 금지하고, 정답의 1순위는 그대로 둔다. 이게 없으면 '하지 마'의 정답이
장면만으로 정해져서(금지할 수 있는 행동 중 가장 높은 것을 뺀다), 문장을 읽지 않고도 문제집을 다 맞힌다.

python -m experiments.order_data data/rl_sharp.jsonl data/order2.jsonl
python -m drone_rl.finetune data/order2.jsonl models/laya-order2 --check data/rl_sharp_check.jsonl --epochs 4
"""

import argparse
import json
import random
from pathlib import Path

from experiments.orders import BAN_MOVES, SEEN, ban_label, do_label, pick_ban, pick_do


def main():
    parser = argparse.ArgumentParser(description="문제집 장면 절반에 말로 하는 지시를 붙인다.")
    parser.add_argument("problems", type=Path, help="collect.py로 만든 문제집 (예: data/rl_sharp.jsonl)")
    parser.add_argument("out", type=Path, help="지시를 붙인 문제집을 저장할 파일 (예: data/order2.jsonl)")
    args = parser.parse_args()
    rng = random.Random(0)
    side = random.Random(5)  # 관계없는 금지는 난수를 따로 뽑는다. 그래서 넣든 빼든 어느 장면에 어떤 종류의 지시가 붙는지는 같다
    counts = {"plain": 0, "ban": 0, "do": 0, "unrelated": 0}
    with args.problems.open(encoding="utf-8") as f_in, args.out.open("w", encoding="utf-8") as f_out:
        for line in f_in:
            row = json.loads(line)
            probs = row["gold"]["maneuver"]["probabilities"]
            kind = rng.choice(["plain", "plain", "ban", "do"])
            if kind == "ban":
                move = pick_ban(probs)
                unrelated = side.random() < 0.5
                if unrelated:
                    move = side.choice([m for m in BAN_MOVES if m != move])
                label = ban_label(probs, move)
                if label is None:
                    kind = "plain"
                elif unrelated:
                    counts["unrelated"] += 1
            elif kind == "do":
                move = pick_do(probs, rng)
                label = do_label(probs, move)
            if kind != "plain":
                row = {**row, "state": {**row["state"], "operator_order": rng.choice(SEEN[(kind, move)])},
                       "gold": {"maneuver": {"probabilities": label}}}
            counts[kind] += 1
            f_out.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(counts)  # unrelated는 ban 가운데 관계없는 행동을 금지한 수


if __name__ == "__main__":
    main()
