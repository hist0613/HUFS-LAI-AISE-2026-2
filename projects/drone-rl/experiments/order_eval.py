"""공부에 쓰지 않은 장면에서 Laya가 말로 한 지시를 따르는지 잰다. 공부한 문장과 처음 듣는 문장으로 나눠 센다.

python -m experiments.order_eval data/rl_sharp_check.jsonl data/order_eval.jsonl models/laya-order2
"""

import argparse
import json
import random
from pathlib import Path

import laya

from drone_rl.judge import QUESTIONS
from experiments.orders import SEEN, UNSEEN, is_korean, obeyed, pick_ban, pick_do


def ask(name, jobs, out):
    """Laya(name)에게 jobs의 장면과 지시를 주고 고른 행동들을 돌려준다. 문제마다 답을 out에 한 줄씩 적는다."""
    model, choices = laya.load(name), []
    with out.open("w", encoding="utf-8") as f:
        for state, job in jobs:
            obs = state if job["order"] is None else {**state, "operator_order": job["order"]}
            choices.append(model.predict(obs, QUESTIONS)["answers"]["maneuver"]["choice"])
            f.write(json.dumps({"model": name, **job, "choice": choices[-1]}, ensure_ascii=False) + "\n")
    return choices


def main():
    parser = argparse.ArgumentParser(description="공부에 쓰지 않은 장면에서 Laya가 말로 한 지시를 따르는지 잰다.")
    parser.add_argument("scenes", type=Path, help="공부에 쓰지 않은 문제집 (예: data/rl_sharp_check.jsonl)")
    parser.add_argument("out", type=Path, help="문제마다 Laya의 답을 적을 파일")
    parser.add_argument("model", help="배운 Laya 폴더 (예: models/laya-order2)")
    args = parser.parse_args()
    rng = random.Random(1)
    jobs = []
    for i, line in enumerate(args.scenes.open(encoding="utf-8")):
        row = json.loads(line)
        probs = row["gold"]["maneuver"]["probabilities"]
        ban, do = pick_ban(probs), pick_do(probs, rng)
        base = {"scene": i, "top": max(probs, key=probs.get), "ban": ban, "do": do}
        jobs.append((row["state"], {**base, "kind": None, "order": None}))
        for words, table in (("seen", SEEN), ("unseen", UNSEEN)):
            if ban == base["top"]:  # '하지 마'는 금지한 행동이 원래 1순위인 장면만 잰다. 지켜야 답이 바뀐다
                jobs.append((row["state"], {**base, "kind": ["ban", words], "order": rng.choice(table[("ban", ban)])}))
            jobs.append((row["state"], {**base, "kind": ["do", words], "order": rng.choice(table[("do", do)])}))

    tally = {}
    for (_, job), choice in zip(jobs, ask(args.model, jobs, args.out)):
        kind, order = job["kind"], job["order"]
        if kind is None:
            key, good = "no order: same as teacher", obeyed(None, None, job["top"], choice)
        elif kind[0] == "ban":
            key, good = f"ban {kind[1]}: avoided", obeyed("ban", job["ban"], job["top"], choice)
        else:
            key, good = f"do {kind[1]}: followed", obeyed("do", job["do"], job["top"], choice)
        for k in [key, f"{key} ({'ko' if is_korean(order) else 'en'})"] if order else [key]:
            n, ok = tally.get(k, (0, 0))
            tally[k] = (n + 1, ok + good)
    print(f"== {args.model}")
    for k, (n, ok) in sorted(tally.items()):
        print(f"  {k:32} {ok:4} / {n:4} = {ok / n:6.1%}")


if __name__ == "__main__":
    main()
