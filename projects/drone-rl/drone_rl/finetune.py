"""문제집으로 Laya를 공부시킨다 (파인튜닝)."""

import argparse
import shutil
from pathlib import Path

from laya.train import TrainConfig, finetune


def main():
    parser = argparse.ArgumentParser(description="문제집으로 Laya를 공부시킨다.")
    parser.add_argument("problems", help="collect.py로 만든 문제집")
    parser.add_argument("out", type=Path, help="배운 Laya를 저장할 폴더 (예: models/laya-rule)")
    parser.add_argument("--check", help="공부에 쓰지 않은 문제집. 공부하기 전과 후의 정답률을 잰다")
    parser.add_argument("--start", default="multilingual", help="공부를 시작할 Laya. 한 번 더 공부시킬 때는 배운 Laya 폴더 (예: models/laya-rl)")
    parser.add_argument("--epochs", type=int, default=4, help="문제집을 몇 번 되풀이해서 풀지")
    args = parser.parse_args()
    finetune(args.problems, args.start, str(args.out), TrainConfig(
        epochs=args.epochs, eval_data=args.check, loss="soft-ce",  # 정답 하나가 아니라 행동별 확률을 배운다
        micro_batch=2, gradient_checkpointing=True,  # 메모리 16 GB 맥에서 도는 크기
        grad_accum=4, head_lr=3e-4))  # 최종 비교의 세 모델을 가르친 값 (Laya 기본값은 8과 1e-4)
    shutil.rmtree(args.out / "checkpoint_latest", ignore_errors=True)  # 배운 Laya와 똑같은 사본이라 지운다


if __name__ == "__main__":
    main()
