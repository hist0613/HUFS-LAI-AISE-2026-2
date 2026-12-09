"""실행 진입점. GUI·백그라운드 감시와 파일 작업 없는 Mock 데모를 구분한다."""

import argparse
import ctypes
import os
import sys
from datetime import date, datetime
from pathlib import Path
from subprocess import list2cmdline


def _ask_admin_restart() -> bool:
    if sys.platform != "win32" or ctypes.windll.shell32.IsUserAnAdmin():
        return False
    prompt = "심볼릭 링크를 만들려면 관리자 권한이 필요할 수 있습니다.\n관리자 권한으로 다시 실행할까요?"
    # MB_YESNO | MB_ICONQUESTION, IDYES
    return ctypes.windll.user32.MessageBoxW(None, prompt, "JAPA 파일 정리", 0x24) == 6


def _restart_as_admin() -> bool:
    runas = ctypes.windll.shell32.ShellExecuteW
    runas.restype = ctypes.c_void_p
    result = runas(None, "runas", sys.executable, list2cmdline(sys.orig_argv[1:]), os.getcwd(), 1)
    if result and result > 32:
        return True
    message = "관리자 권한 재실행이 취소되었거나 실패했습니다. 현재 권한으로 계속합니다."
    ctypes.windll.user32.MessageBoxW(None, message, "JAPA 파일 정리", 0x30)  # MB_ICONWARNING
    return False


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
    mode.add_argument("--background", action="store_true", help="저장된 폴더를 창 없이 감시 (로그인 자동 시작 등록 아님)")
    mode.add_argument("--stop-background", action="store_true", help="실행 중 GUI와 감시를 완전히 종료")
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
    if args.demo and (args.cli or args.background or args.stop_background):
        parser.error("--demo는 --cli, --background, --stop-background와 함께 사용할 수 없습니다.")

    if bool(args.journal) != bool(args.plan):
        parser.error("--plan과 --journal은 함께 지정해주세요.")

    if not args.cli and (
        args.modified_from is not None
        or args.modified_to is not None
        or args.extensions
    ):
        parser.error("스캔 필터는 --cli와 함께 지정해주세요.")

    if args.demo and (args.plan or args.undo):
        parser.error("--demo는 실제 실행이나 원복과 함께 쓸 수 없습니다.")
    if args.cli or args.plan or args.undo:
        interactive = sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty()
        if interactive and _ask_admin_restart() and _restart_as_admin():
            return 0

    if args.plan or args.undo:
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

    not_headless = os.name != "posix" or os.environ.get("DISPLAY") is not None
    if not args.demo and (args.gui or args.background or args.stop_background):
        from app_session import AppSession

        session = AppSession()
        try:
            acquired = session.acquire()
            if acquired and not args.stop_background and _ask_admin_restart():
                session.close()  # 새 프로세스가 시작 즉시 세션 잠금을 얻을 수 있게 한다.
                if _restart_as_admin():
                    return 0
                acquired = session.acquire()
            if not acquired:
                if not args.background:
                    session.send("quit" if args.stop_background else "show")
                print("기존 프로그램에 요청했습니다. 종료 중이면 정리가 끝날 때까지 기다리세요.")
                return 0
            if args.stop_background:
                print("실행 중인 프로그램이 없습니다.")
                return 0
            if not not_headless:
                print("감시 승인 창을 표시할 데스크톱 환경이 필요합니다.")
                return 1
            from gui import launch
            launch(background=args.background, session=session, source_root=args.source,
                   output_root=args.output, auto_scan=args.auto_scan)
        except (OSError, ValueError, RuntimeError) as error:
            print(f"프로그램 실행 실패: {error}")
            return 1
        finally:
            session.close()
    elif args.gui and not_headless:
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
