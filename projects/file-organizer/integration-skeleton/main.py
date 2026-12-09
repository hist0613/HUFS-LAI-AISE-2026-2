"""실행 진입점. GUI·백그라운드 감시와 파일 작업 없는 Mock 데모를 구분한다."""

import argparse, os
from pathlib import Path


def main() -> int:
    """실행 옵션 -> 종료 코드. TODO: 각 담당 모듈의 내부 구현 완료 후 사용."""
    parser = argparse.ArgumentParser(description="자동 파일 정리 통합 스켈레톤")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--gui", action="store_true", help="GUI 기본 화면 열기")
    mode.add_argument("--cli", nargs=2, metavar=("SOURCE", "OUTPUT"), help="CLI 연결 지점")
    mode.add_argument("--background", action="store_true", help="저장된 폴더를 창 없이 감시 (로그인 자동 시작 등록 아님)")
    mode.add_argument("--stop-background", action="store_true", help="실행 중 GUI와 감시를 완전히 종료")
    parser.add_argument("--demo", action="store_true", help="Mock 데이터로 실행 (실제 파일 작업 없음)")
    args = parser.parse_args()
    if args.demo and (args.cli or args.background or args.stop_background):
        parser.error("--demo는 --cli, --background, --stop-background와 함께 사용할 수 없습니다.")

    not_headless = os.name != "posix" or os.environ.get("DISPLAY") is not None
    if not args.demo and (args.gui or args.background or args.stop_background):
        from app_session import AppSession

        session = AppSession()
        try:
            if not session.acquire():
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
            launch(background=args.background, session=session)
        except (OSError, ValueError, RuntimeError) as error:
            print(f"프로그램 실행 실패: {error}")
            return 1
        finally:
            session.close()
    elif args.gui and not_headless:
        from gui import launch

        launch(demo=args.demo)
    elif args.demo:
        from demo import run_cli

        if args.gui:
            print(f"headless 환경이므로, cli로 재개합니다.")

        run_cli()
    elif args.cli:
        from cli import run_cli

        try:
            run_cli(*(str(Path(path).resolve()) for path in args.cli))
        except (NotImplementedError, ValueError, OSError, RuntimeError) as error:
            print(error)
            return 1
    else:
        parser.print_help()
        print("핵심 로직은 TODO입니다. --demo 또는 --gui --demo로 Mock 흐름을 확인하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
