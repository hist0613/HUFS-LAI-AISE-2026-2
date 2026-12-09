"""문제집을 만든다. 드론이 나는 동안 장면과 선생님의 답을 한 줄씩 적는다."""

import argparse
import json
import random
from functools import cache
from itertools import count
from multiprocessing import Pool
from pathlib import Path

from drone_rl.judge import DECIDERS, MANEUVERS, QUESTIONS, load_decider, scene
from drone_rl.run import DECISIONS_PER_S, run_episode

FLIGHTS = 24  # 이만큼씩 날리면서 장면이 다 모일 때까지 되풀이한다
KEEP = 1 / 3  # 1/3초 뒤의 장면은 거의 같아서 셋 중 하나만 적는다
WRONG = 0.05  # 판단 20번에 한 번쯤 1초 동안 일부러 엉뚱하게 난다. 잘못 들었을 때 돌아오는 답도 있어야 한다
SHARPEN_POWER = 10  # 온도 0.1. 연습생은 가장 높은 행동의 확률도 가운데값이 0.23이라 Laya가 차이를 배우기 어렵다
TEACHERS = ("rule", "rl")  # 문제집의 선생님. none은 늘 직진이라 다른 행동이 모이지 않아 끝나지 않는다

load = cache(load_decider)  # 비행마다 모델을 다시 불러오지 않는다


def note_down(teacher, driver, seed, rows):
    """driver가 고른 행동으로 날면서 teacher가 고른 행동과 답을 rows에 적는 판단 함수를 만든다."""
    rng = random.Random(seed)
    wrong = []  # 앞으로 할 엉뚱한 행동

    def choose(obs, last):
        mv, probs = teacher(obs, last)
        if rng.random() < KEEP:
            rows.append((mv, {"seed": seed, "state": scene(obs, last), "questions": QUESTIONS,
                              "gold": {"maneuver": {"probabilities": probs}}}))
        if driver is not teacher:
            mv, _ = driver(obs, last)
        if not wrong and rng.random() < WRONG:
            wrong.extend([rng.choice(MANEUVERS)] * DECISIONS_PER_S)
        return (wrong.pop() if wrong else mv), probs
    return choose


def sharpen(probs, power=SHARPEN_POWER):
    """확률을 power제곱한 뒤 합이 1이 되게 나눈다. 가장 높은 행동과 행동들의 순서는 그대로다."""
    raised = {name: p ** power for name, p in probs.items()}
    total = sum(raised.values())
    return {name: p / total for name, p in raised.items()}


def fly(job):
    teacher, driver, seed = job
    rows = []
    run_episode(seed, note_down(load(teacher), load(driver), seed, rows), 60.0, stop_at_hit=True)
    return rows


def main():
    parser = argparse.ArgumentParser(description="드론이 나는 동안 선생님의 답을 적어 문제집을 만든다.")
    parser.add_argument("teacher", choices=TEACHERS, help="답을 적는 선생님")
    parser.add_argument("out", type=Path, help="문제집을 저장할 파일(jsonl)")
    parser.add_argument("--driver", choices=DECIDERS, help="드론을 날리는 쪽. 안 쓰면 선생님이 직접 난다")
    parser.add_argument("--scenes", type=int, default=3000)
    parser.add_argument("--first-seed", type=int, default=200000)
    parser.add_argument("--sharpen", action="store_true", help="선생님의 확률을 10제곱해 날카롭게 만든다(온도 0.1)")
    args = parser.parse_args()
    driver = args.driver or args.teacher
    args.out.parent.mkdir(parents=True, exist_ok=True)

    hold_count = args.scenes // 3  # 직진이 너무 많으면 Laya가 늘 직진만 고르게 된다. 그래서 셋 중 하나만 직진으로 채운다
    other_count = args.scenes - hold_count
    holds, others = [], []
    with Pool(3 if driver.startswith("laya") else None) as pool:  # Laya는 커서 한꺼번에 3개까지만 띄운다
        for first in count(args.first_seed, FLIGHTS):
            for rows in pool.imap(fly, [(args.teacher, driver, seed) for seed in range(first, first + FLIGHTS)]):
                for mv, row in rows:
                    (holds if mv == "hold_course" else others).append(row)
            print(f"시드 {first + FLIGHTS - 1}까지 직진 {len(holds)}개, 다른 행동 {len(others)}개", flush=True)
            if len(holds) >= hold_count and len(others) >= other_count:
                break
    rng = random.Random(0)
    rows = rng.sample(holds, hold_count) + rng.sample(others, other_count)
    rng.shuffle(rows)
    with args.out.open("w", encoding="utf-8") as f:
        for row in rows:
            probs = row["gold"]["maneuver"]["probabilities"]
            if args.sharpen:
                probs = sharpen(probs)
            # 날카롭게 만든 뒤에 반올림해야 아주 가까운 두 행동의 순서가 남는다
            row["gold"]["maneuver"]["probabilities"] = {name: round(p, 3) for name, p in probs.items()}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
