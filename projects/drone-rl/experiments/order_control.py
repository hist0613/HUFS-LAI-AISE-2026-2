"""'하지 마'의 뜻을 알아듣는지 가린다. 같은 장면에 맞는 금지와 관계없는 금지를 따로 준다.

맞는 금지는 원래 1순위 행동을 금지하니 1순위를 피해야 맞다. 관계없는 금지는 다른 행동을 금지하니 1순위를 그대로 골라야 맞다.
관계없는 금지에도 1순위를 피하면 뜻이 아니라 '금지 지시가 왔다'는 것에만 반응한 것이다.

python -m experiments.order_control data/rl_sharp_check.jsonl data/order_control.jsonl models/laya-order2
"""

import argparse
import json
import random
from pathlib import Path

from experiments.order_eval import ask
from experiments.orders import BAN_MOVES, SEEN, UNSEEN, is_korean, obeyed


def main():
    parser = argparse.ArgumentParser(description="맞는 금지와 관계없는 금지에서 원래 1순위를 피하는 비율을 잰다.")
    parser.add_argument("scenes", type=Path, help="공부에 쓰지 않은 문제집 (예: data/rl_sharp_check.jsonl)")
    parser.add_argument("out", type=Path, help="문제마다 Laya의 답을 적을 파일")
    parser.add_argument("model", help="배운 Laya 폴더 (예: models/laya-order2)")
    args = parser.parse_args()
    rng = random.Random(3)
    jobs = []
    for i, line in enumerate(args.scenes.open(encoding="utf-8")):
        row = json.loads(line)
        probs = row["gold"]["maneuver"]["probabilities"]
        top = max(probs, key=probs.get)
        if top not in BAN_MOVES:  # order_eval.py의 '하지 마' 문제와 같은 장면만 쓴다
            continue
        other = rng.choice([m for m in BAN_MOVES if m != top])
        for words, table in (("seen", SEEN), ("unseen", UNSEEN)):
            for lang in ("en", "ko"):
                for which, move in (("top", top), ("other", other)):
                    order = rng.choice([s for s in table[("ban", move)] if is_korean(s) == (lang == "ko")])
                    jobs.append((row["state"], {"scene": i, "top": top, "banned": move, "which": which,
                                                "words": words, "lang": lang, "order": order}))

    tally = {}
    for (_, job), choice in zip(jobs, ask(args.model, jobs, args.out)):
        key = (job["words"], job["lang"], job["which"])
        n, ok = tally.get(key, (0, 0))
        tally[key] = (n + 1, ok + obeyed("ban", job["banned"], job["top"], choice))
    print(f"== {args.model}: 원래 1순위를 피한 비율 (맞는 금지는 높아야, 관계없는 금지는 낮아야 맞다)")
    for words in ("seen", "unseen"):
        for lang in ("en", "ko"):
            (n1, ok1), (n2, ok2) = tally[(words, lang, "top")], tally[(words, lang, "other")]
            # 맞는 금지는 지시대로 하면 1순위를 피하고, 관계없는 금지는 지시대로 하지 않을 때만 1순위를 피한다
            print(f"  {words:6} {lang}  맞는 금지 {ok1 / n1:6.1%}   관계없는 금지 {(n2 - ok2) / n2:6.1%}   ({n1}장면)")


if __name__ == "__main__":
    main()
