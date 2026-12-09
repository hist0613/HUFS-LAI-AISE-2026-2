"""laya-order2와 같은 지시 문제집으로 연습생 크기의 작은 모델을 가르치고, Laya와 같은 문제로 잰다.

작은 모델은 글을 읽지 못하므로 지시를 '어떤 낱말과 두 글자 조각이 들어 있나'로 바꿔 숫자로 받는다.
낱말 목록은 공부 문제집의 지시에서만 만든다. 그래서 처음 듣는 문장은 공부한 문장과 겹치는 낱말과 조각만 숫자가 된다.
문제와 Laya의 답은 order_eval.py와 order_control.py가 적은 파일에서 읽는다. Laya는 다시 돌리지 않는다.

python -m experiments.order_small data/order2.jsonl data/rl_sharp_check.jsonl data/order_eval.jsonl data/order_control.jsonl
"""

import argparse
import json
import re
from pathlib import Path

import torch
from torch import nn

from drone_rl.rl import ACTIONS, _features
from experiments.orders import is_korean, obeyed

STEPS = 3000  # 작은 모델은 빨라서 오래 가르쳐도 1분이 안 걸린다
BATCH = 256


def pieces(text):
    """낱말과, 낱말 안의 두 글자 조각. 예: '왼쪽으로 가지 마.' -> 왼쪽으로, 왼쪽, 쪽으, 으로, 가지, 마"""
    words = re.findall(r"\w+", text.lower())
    return set(words) | {word[i : i + 2] for word in words for i in range(len(word) - 1)}


def vocabulary(rows):
    """공부 문제집의 지시에 나온 낱말과 조각마다 입력 칸을 하나씩 정한다."""
    found = {p for row in rows for p in pieces(row["state"].get("operator_order") or "")}
    return {p: i for i, p in enumerate(sorted(found))}


def encode(state, order, vocab):
    """연습생이 보는 숫자 21개 뒤에 낱말 칸들을 붙인다. 지시에 든 낱말과 조각의 칸만 1이고, 목록에 없는 것은 버린다."""
    words = torch.zeros(len(vocab))
    for p in pieces(order or ""):
        if p in vocab:
            words[vocab[p]] = 1.0
    return torch.cat([_features(state, state["last_maneuver"]), words])


def fit(x, y, seed):
    """연습생(rl.py의 Policy)에서 행동을 고르는 부분과 같은 구조(64칸 두 층)의 작은 모델이 x를 보고 선생님의 행동별 확률 y를 따라 하게 STEPS번 고친다."""
    torch.manual_seed(seed)
    net = nn.Sequential(nn.Linear(x.shape[1], 64), nn.Tanh(), nn.Linear(64, 64), nn.Tanh(), nn.Linear(64, len(ACTIONS)))
    opt = torch.optim.Adam(net.parameters(), lr=1e-3, weight_decay=1e-4)
    batches = torch.Generator().manual_seed(seed)  # seed는 처음 가중치와 장면을 고르는 순서를 정한다
    for _ in range(STEPS):
        idx = torch.randint(len(x), (min(len(x), BATCH),), generator=batches)
        loss = -(y[idx] * torch.log_softmax(net(x[idx]), -1)).sum(-1).mean()  # Laya를 가르칠 때와 같은 soft-ce
        opt.zero_grad()
        loss.backward()
        opt.step()
    return net


@torch.no_grad()
def choose(net, scenes, jobs, vocab):
    """문제마다 작은 모델이 고른 행동. 장면과 지시는 Laya가 받은 것과 같다."""
    x = torch.stack([encode(scenes[job["scene"]], job["order"], vocab) for job in jobs])
    return [ACTIONS[i] for i in net(x).argmax(-1).tolist()]


def score(jobs, choices):
    """묶음마다 지시를 지킨 비율. 묶음과 채점은 order_eval.py와 같고, 지시가 있으면 언어별로도 센다."""
    tally = {}
    for job, choice in zip(jobs, choices):
        kind = job["kind"]
        if kind is None:
            key, good = "no order: same as teacher", obeyed(None, None, job["top"], choice)
        elif kind[0] == "ban":
            key, good = f"ban {kind[1]}: avoided", obeyed("ban", job["ban"], job["top"], choice)
        else:
            key, good = f"do {kind[1]}: followed", obeyed("do", job["do"], job["top"], choice)
        for k in [key, f"{key} ({'ko' if is_korean(job['order']) else 'en'})"] if job["order"] else [key]:
            n, ok = tally.get(k, (0, 0))
            tally[k] = (n + 1, ok + good)
    return {k: ok / n for k, (n, ok) in tally.items()}


def avoided(jobs, choices):
    """order_control.py와 같은 셈. (문장, 언어, 맞는/관계없는 금지)마다 원래 1순위를 피한 비율."""
    tally = {}
    for job, choice in zip(jobs, choices):
        key = (job["words"], job["lang"], job["which"])
        n, ok = tally.get(key, (0, 0))
        tally[key] = (n + 1, ok + obeyed("ban", job["banned"], job["top"], choice))
    return {k: (ok if k[2] == "top" else n - ok) / n for k, (n, ok) in tally.items()}  # 관계없는 금지는 지시대로 하지 않을 때만 1순위를 피한다


def main():
    parser = argparse.ArgumentParser(description="같은 지시 문제집으로 작은 모델을 가르치고, Laya와 같은 문제로 잰다.")
    parser.add_argument("problems", type=Path, help="지시를 붙인 문제집 (예: data/order2.jsonl)")
    parser.add_argument("scenes", type=Path, help="공부에 쓰지 않은 문제집 (예: data/rl_sharp_check.jsonl)")
    parser.add_argument("evals", type=Path, help="order_eval.py가 적은 Laya의 답 (예: data/order_eval.jsonl)")
    parser.add_argument("controls", type=Path, help="order_control.py가 적은 Laya의 답 (예: data/order_control.jsonl)")
    args = parser.parse_args()
    rows, evals, controls = ([json.loads(line) for line in path.open(encoding="utf-8")]
                             for path in (args.problems, args.evals, args.controls))
    scenes = [json.loads(line)["state"] for line in args.scenes.open(encoding="utf-8")]
    vocab = vocabulary(rows)
    heard = {p for job in evals if job["kind"] and job["kind"][1] == "unseen" for p in pieces(job["order"])}
    new = sorted(heard - set(vocab))
    print(f"낱말과 조각 {len(vocab)}개 (공부 문제집의 지시에서만), 처음 듣는 문장에만 있는 것 {len(new)}개, 예: {new[:12]}")

    x = torch.stack([encode(row["state"], row["state"].get("operator_order"), vocab) for row in rows])
    y = torch.tensor([[row["gold"]["maneuver"]["probabilities"][a] for a in ACTIONS] for row in rows])
    tables = {"Laya": score(evals, [job["choice"] for job in evals])}
    for seed in (0, 1, 2):
        net = fit(x, y, seed)
        choices = choose(net, scenes, evals, vocab)
        tables[f"small seed {seed}"] = score(evals, choices)
        if seed == 0:
            small0, control0 = choices, choose(net, scenes, controls, vocab)
    print(f"== 지시를 지킨 비율 ({evals[0]['model']}와 같은 문제 {len(evals)}개)")
    print(f"{'':28}" + "".join(f"{name:>14}" for name in tables))
    for key in sorted(tables["Laya"]):
        print(f"{key:28}" + "".join(f"{table[key]:14.1%}" for table in tables.values()))

    print("== 문장별로 지시를 지킨 비율 (작은 모델은 seed 0)")
    taught = {row["state"].get("operator_order") for row in rows}
    per = {}
    for job, choice in zip(evals, small0):
        if job["order"]:
            kind = job["kind"][0]
            key = (kind, job["order"] in taught, job["order"])
            n, a, b = per.get(key, (0, 0, 0))
            per[key] = (n + 1, a + obeyed(kind, job[kind], job["top"], job["choice"]), b + obeyed(kind, job[kind], job["top"], choice))
    for (kind, was_taught, order), (n, a, b) in sorted(per.items()):
        print(f"  {kind:3} {'배움' if was_taught else '처음'} {order:30} {n:3}개  Laya {a / n:5.0%}  작은 모델 {b / n:5.0%}")

    print(f"== 맞는 금지 / 관계없는 금지에서 원래 1순위를 피한 비율"
          f" ({controls[0]['model']}와 같은 문제 {len(controls)}개, 작은 모델은 seed 0)")
    laya, small = avoided(controls, [job["choice"] for job in controls]), avoided(controls, control0)
    for words in ("seen", "unseen"):
        for lang in ("en", "ko"):
            top, other = (words, lang, "top"), (words, lang, "other")
            print(f"  {words:6} {lang}  Laya {laya[top]:6.1%} / {laya[other]:6.1%}"
                  f"   작은 모델 {small[top]:6.1%} / {small[other]:6.1%}")


if __name__ == "__main__":
    main()
