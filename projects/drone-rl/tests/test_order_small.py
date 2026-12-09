"""experiments/order_small.py 시험. 모델 없이, 작은 모델이 지시 문장을 어떤 숫자로 받는지 본다."""

import torch

from drone_rl.rl import DISTANCES, INPUT_SIZE, SECTORS
from experiments.order_small import encode, pieces, vocabulary

SCENE = {"sector_range_m": dict.fromkeys(SECTORS, 5.0), "sectors_blocked": 0, **dict.fromkeys(DISTANCES, 5.0),
         "target": {"visible": True, "bearing_deg": 0.0, "range_m": 2.0, "unseen_for_s": 0.0}, "last_maneuver": "brake"}


def test_pieces_are_words_and_two_letter_pieces_inside_each_word():
    assert pieces("왼쪽으로 가지 마.") == {"왼쪽으로", "왼쪽", "쪽으", "으로", "가지", "마"}
    assert pieces("Don't go UP.") == {"don", "do", "on", "t", "go", "up"}  # 소문자로 바꾸고 작은따옴표에서 끊는다


def test_vocabulary_comes_only_from_training_orders():
    rows = [{"state": {"operator_order": s}} for s in ("Do not go left.", "멈추세요.")] + [{"state": {}}]
    vocab = vocabulary(rows)
    assert list(vocab) == sorted(pieces("Do not go left.") | pieces("멈추세요."))  # 칸 순서가 늘 같아야 다시 돌려도 같다
    plain = encode(SCENE, None, vocab)
    assert plain.shape == (INPUT_SIZE + len(vocab),) and not plain[INPUT_SIZE:].any()
    assert torch.equal(encode(SCENE, "Halt.", vocab), plain)  # 목록에 없는 낱말과 조각뿐이면 지시가 없는 것과 같다
    heard = encode(SCENE, "Veer left.", vocab)[INPUT_SIZE:]
    assert {p for p, i in vocab.items() if heard[i]} == {"left", "le", "ef", "ft"}  # 공부한 낱말과 조각만 켜진다
