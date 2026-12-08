"""같은 시드로 반복 비행해 원본 JSONL, 요약 CSV와 Markdown 표를 저장한다.

예: python -m drone_rl.evaluate rule --episodes 50 --seconds 60
judge.py의 DECIDERS에 등록된 판단과 단일 코스를 사용한다. 시간 평균은 성공한 비행만 센다.
"""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import sys

from drone_rl.judge import DECIDERS, load_decider
from drone_rl.run import run_episode


def summarize(rows):
    """실행이 완료된 비행을 판단 방식별로 집계한다. 성공 0건의 시간 평균은 None이다."""
    summaries = []
    for decide in dict.fromkeys(row["decide"] for row in rows):
        results = [row["result"] for row in rows if row["decide"] == decide]
        times = [result["time_s"] for result in results if result["success"]]
        hits = sum(result["collisions"] > 0 for result in results)
        summaries.append({
            "decide": decide, "episodes": len(results), "successes": len(times),
            "success_rate": len(times) / len(results), "collision_flights": hits,
            "collision_rate": hits / len(results),
            "mean_success_time_s": round(sum(times) / len(times), 2) if times else None,
        })
    return summaries


def _table(summaries):
    lines = ["| 판단 | 비행 수 | 성공 수 | 성공률 | 충돌 비행 수 | 충돌률 | 성공 평균 시간(s) |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for row in summaries:
        mean = row["mean_success_time_s"]
        time = "—" if mean is None else f"{mean:.2f}"
        lines.append(f"| {row['decide']} | {row['episodes']} | {row['successes']} | "
                     f"{row['success_rate']:.1%} | {row['collision_flights']} | "
                     f"{row['collision_rate']:.1%} | {time} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decisions", nargs="+", choices=DECIDERS)
    parser.add_argument("--episodes", type=int, default=50, help="판단 방식당 비행 수")
    parser.add_argument("--seed-start", type=int, default=0, help="연속 시드의 시작값; 개발 점검은 1000 이상 사용")
    parser.add_argument("--seconds", type=float, default=60.0, help="비행당 제한시간(초)")
    parser.add_argument("--output", type=Path, help="새 결과 폴더; 생략하면 UTC 시각으로 생성")
    args = parser.parse_args()
    if args.episodes <= 0 or args.seed_start < 0 or not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("episodes와 seconds는 양수이고 유한해야 하며, seed-start는 0 이상이어야 합니다")
    if len(set(args.decisions)) != len(args.decisions):
        parser.error("판단 방식을 중복해서 지정할 수 없습니다")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = args.output or Path("results") / f"evaluation-{stamp}"
    try:
        output.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error(f"기존 결과를 덮어쓰지 않습니다. 새 output 경로를 지정하세요: {output}")
    metadata = {
        "created_utc": stamp, "python": platform.python_version(), "platform": platform.platform(),
        "decisions": args.decisions, "episodes": args.episodes, "seed_start": args.seed_start,
        "seconds": args.seconds,
        "source_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in sorted(Path(__file__).parent.glob("*.py"))},
    }
    (output / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"결과 저장: {output.resolve()}", file=sys.stderr, flush=True)
    rows = []
    with (output / "episodes.jsonl").open("w", encoding="utf-8") as raw:
        for decide in args.decisions:
            try:
                choose = load_decider(decide)  # 같은 모델을 모든 시드에서 재사용한다.
            except (Exception, KeyboardInterrupt) as error:
                row = {"decide": decide, "stage": "load", "error": f"{type(error).__name__}: {error}"}
                raw.write(json.dumps(row, ensure_ascii=False) + "\n")
                raw.flush()
                raise
            for seed in range(args.seed_start, args.seed_start + args.episodes):
                row = {"decide": decide, "seed": seed}
                try:
                    row["result"] = run_episode(seed=seed, decide=choose, seconds=args.seconds)
                except (Exception, KeyboardInterrupt) as error:
                    row["error"] = f"{type(error).__name__}: {error}"
                    raise  # 모델 부재나 실행 오류를 비행 실패로 집계하지 않는다.
                finally:
                    raw.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                    raw.flush()  # 뒤 비행이 실패하거나 중단돼도 앞선 비행 결과는 남긴다.
                rows.append(row)
                print(f"{decide}: {seed - args.seed_start + 1}/{args.episodes} (seed={seed})",
                      file=sys.stderr, flush=True)
    summaries = summarize(rows)
    with (output / "summary.csv").open("w", encoding="utf-8", newline="") as summary:
        writer = csv.DictWriter(summary, fieldnames=list(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)
    table = _table(summaries)
    (output / "summary.md").write_text(table, encoding="utf-8")
    print(table, end="")


if __name__ == "__main__":
    main()
