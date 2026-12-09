"""실행 진입점. --demo는 Mock 흐름, 일반 --gui/--cli는 미구현 스켈레톤."""

import argparse
import os
from datetime import date, datetime
from pathlib import Path


def _scan_boundary(value: str) -> date | datetime:
    message = "현지 날짜 YYYY-MM-DD 또는 UTC 시각 YYYY-MM-DDTHH:MM:SSZ 형식을 사용해주세요."
    parsed: date | datetime
    try:
        if value.endswith("Z"):
            parsed = datetime.fromisoformat(value)
            normalized = parsed.isoformat(timespec="seconds").removesuffix("+00:00") + "Z"
        else:
            parsed = date.fromisoformat(value)
            normalized = parsed.isoformat()
    except ValueError as error:
        raise argparse.ArgumentTypeError(message) from error
    if normalized != value:
        raise argparse.ArgumentTypeError(message)
    return parsed


def main() -> int:
    """실행 옵션 -> 종료 코드. TODO: 각 담당 모듈의 내부 구현 완료 후 사용."""
    parser = argparse.ArgumentParser(
        description="자동 파일 정리 통합 스켈레톤",
        epilog="수정일 입력 예: 2026-12-09 (현지 날짜), 2026-12-08T17:30:00Z (UTC 시각)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--gui", action="store_true", help="GUI 기본 화면 열기")
    mode.add_argument("--cli", nargs=2, metavar=("SOURCE", "OUTPUT"), help="CLI 연결 지점")
    mode.add_argument("--plan", metavar="PLAN.json", help="Windows에서 계획 미리보기 후 실행")
    mode.add_argument("--undo", metavar="JOB.jsonl", help="Windows에서 완료한 작업을 원복")
    parser.add_argument("--journal", metavar="JOB.jsonl", help="새 작업 기록 경로 (--plan과 함께 사용)")
    parser.add_argument("--demo", action="store_true", help="Mock 데이터로 실행 (실제 파일 작업 없음)")
    parser.add_argument("--source", default="", help="GUI 시작 시 기본 원본 폴더")
    parser.add_argument("--output", default="", help="GUI 시작 시 기본 결과 폴더")
    parser.add_argument("--auto-scan", action="store_true", help="GUI 시작 시 자동 탐색 실행")
    parser.add_argument(
        "--modified-from", type=_scan_boundary, metavar="DATE_OR_UTC", help="수정일 시작 포함 (현지 날짜 또는 UTC 시각)"
    )
    parser.add_argument(
        "--modified-to", type=_scan_boundary, metavar="DATE_OR_UTC", help="수정일 종료 포함 (현지 날짜 또는 UTC 시각)"
    )
    parser.add_argument("--extensions", nargs="+", default=(), metavar="EXT", help="스캔할 파일 확장자 목록")
    args = parser.parse_args()
    if bool(args.journal) != bool(args.plan):
        parser.error("--plan과 --journal은 함께 지정해주세요.")
    if args.plan or args.undo:
        if args.demo:
            parser.error("--demo는 실제 실행이나 원복과 함께 쓸 수 없습니다.")
        try:
            if args.plan:
                from cli import run_plan

                run_plan(args.plan, os.path.abspath(args.journal))
            else:
                from executor import rollback_job

                entries = rollback_job(os.path.abspath(args.undo))
                print(f"{len(entries)}건 원복했습니다.")
            return 0
        except (KeyError, TypeError, ValueError, OSError, RuntimeError, EOFError) as error:
            print(error)
            return 1
    if args.demo and args.cli:
        parser.error("--demo는 고정 샘플을 사용합니다. --cli 경로 옵션을 빼주세요.")
    if not args.cli and (args.modified_from is not None or args.modified_to is not None or args.extensions):
        parser.error("스캔 필터는 --cli와 함께 지정해주세요.")

    not_headless = os.name != "posix" or os.environ.get("DISPLAY") is not None
    if args.gui and not_headless:
        from gui import launch

        launch(demo=args.demo, source_root=args.source, output_root=args.output, auto_scan=args.auto_scan)
    elif args.demo:
        from demo import run_cli

        if args.gui:
            print(f"headless 환경이므로, cli로 재개합니다.")

        run_cli()
    elif args.cli:
        from cli import run_cli

        try:
            run_cli(
                *(str(Path(path).resolve()) for path in args.cli),
                modified_from=args.modified_from,
                modified_to=args.modified_to,
                extensions=tuple(args.extensions),
            )
        except (NotImplementedError, ValueError, OSError, RuntimeError) as error:
            print(error)
            return 1
    else:
        parser.print_help()
        print("핵심 로직은 TODO입니다. --demo 또는 --gui --demo로 Mock 흐름을 확인하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
