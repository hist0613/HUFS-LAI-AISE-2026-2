"""Ollama 서버 전용 포트 기동 및 JAPA 복사용 설정 안내 스크립트."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def main() -> int:
    parser = argparse.ArgumentParser(description="Ollama 서버 전용 포트 기동 및 JAPA 설정 안내")
    parser.add_argument("positional_model", nargs="?", default="", help="사용할 모델명 (예: gemma4:e2b)")
    parser.add_argument("--model", default="", help="사용할 모델명 (예: gemma4:e2b)")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--cpu", action="store_true", help="CPU 전용으로 실행")
    mode_group.add_argument("--gpu", action="store_true", help="GPU로 실행 (기본값)")
    parser.add_argument("--port", type=int, default=0, help="사용할 포트 번호 (기본: 빈 포트 자동 선택)")
    parser.add_argument("--dry-run", action="store_true", help="설정 출력만 확인하고 서버를 켜지 않음")
    args = parser.parse_args()

    model = (args.model or args.positional_model).strip()
    if not model:
        model = input("사용할 모델명 (엔터=gemma4:e2b): ").strip() or "gemma4:e2b"

    use_cpu = args.cpu
    if not args.cpu and not args.gpu and not args.dry_run:
        ans = input("CPU 전용으로 실행할까요? (y/N, 기본=GPU): ").strip().lower()
        use_cpu = ans in ("y", "yes")

    port = args.port if args.port > 0 else _find_free_port()
    env = os.environ.copy()
    env["OLLAMA_HOST"] = f"127.0.0.1:{port}"
    if use_cpu:
        env["CUDA_VISIBLE_DEVICES"] = "-1"
        env["HIP_VISIBLE_DEVICES"] = "-1"
        mode_label = "CPU 전용"
    else:
        mode_label = "GPU (기본값)"

    print()
    print("=" * 60)
    print("[복사용] JAPA LLM 설정 값")
    print(f"  LLM 서버 주소 (endpoint): http://localhost:{port}/v1/chat/completions")
    print(f"  모델 (model):             {model}")
    print(f"  실행 모드:                {mode_label}")
    print("=" * 60)
    print("(이 창을 닫거나 Ctrl+C를 누르면 Ollama 서버가 종료됩니다.)")
    print()

    if args.dry_run:
        return 0

    ollama_bin = shutil.which("ollama")
    if not ollama_bin:
        print("[오류] ollama 실행 파일을 찾을 수 없습니다. PATH 또는 Ollama 설치를 확인해 주세요.")
        return 1

    try:
        return subprocess.run([ollama_bin, "serve"], env=env).returncode
    except KeyboardInterrupt:
        print("\nOllama 서버를 종료했습니다.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
