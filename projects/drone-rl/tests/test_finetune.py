"""finetune.py 시험. 진짜로 가르치지 않고 laya의 finetune을 가짜로 바꿔 둔다."""

import sys

from drone_rl import finetune


def test_teaches_with_soft_labels_and_drops_the_copy(monkeypatch, tmp_path):
    calls = []

    def fake(data, start, out, config):  # 진짜처럼 배운 Laya와 사본(checkpoint_latest)을 저장한다
        calls.append((data, start, out, config))
        copy = tmp_path / "laya-rl" / "checkpoint_latest"
        copy.mkdir(parents=True)
        (copy / "model.safetensors").write_bytes(b"w")
        (copy.parent / "model.safetensors").write_bytes(b"w")

    monkeypatch.setattr(finetune, "finetune", fake)
    monkeypatch.setattr(sys, "argv", ["finetune", "data/rl.jsonl", str(tmp_path / "laya-rl"), "--check", "data/rl_check.jsonl"])
    finetune.main()
    data, start, out, config = calls[0]
    assert (data, start, out) == ("data/rl.jsonl", "multilingual", str(tmp_path / "laya-rl"))
    assert (config.loss, config.epochs, config.eval_data) == ("soft-ce", 4, "data/rl_check.jsonl")
    assert (config.micro_batch, config.grad_accum, config.head_lr, config.gradient_checkpointing) == (2, 4, 3e-4, True)
    assert not (tmp_path / "laya-rl" / "checkpoint_latest").exists()
    assert (tmp_path / "laya-rl" / "model.safetensors").exists()
