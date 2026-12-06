"""Role A/D: CLI 입출력. 함수 내부에서 분류/파일 실행 알고리즘을 만들지 않는다."""

from typing import Any

from models import LLMRequest, Plan, ScannedFile

_MAX_CONFIRM_RETRIES = 3


def _sanitize_text(value: str) -> str:
    """터미널 제어 문자(ANSI 이스케이프 포함)를 이스케이프해 출력 위조를 막는다."""
    parts: list[str] = []
    for ch in value:
        code = ord(ch)
        if ch == "\n":
            parts.append("\\n")
        elif ch == "\r":
            parts.append("\\r")
        elif ch == "\t":
            parts.append("\\t")
        elif code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            parts.append(f"\\x{code:02x}")
        else:
            parts.append(ch)
    return "".join(parts)


def _validate_llm_request(request: Any) -> None:
    """LLMRequest 최상위 구조와 전송 직전 프라이버시 조건을 검증한다."""
    if not isinstance(request, dict):
        raise ValueError("LLM 요청은 dict여야 합니다.")
    for key in ("files", "output_dirs", "excerpts"):
        if key not in request:
            raise ValueError(f"LLM 요청에 필수 키가 누락되었습니다: {key}")
        if not isinstance(request[key], list):
            raise ValueError(f"LLM 요청의 '{key}' 항목은 list여야 합니다.")

    seen_file_ids: set[str] = set()
    for entry in request["files"]:
        if not isinstance(entry, dict):
            raise ValueError("files 항목은 dict여야 합니다.")
        missing = [k for k in ("file_id", "rel_path", "size_bytes", "mtime", "selected") if k not in entry]
        if missing:
            raise ValueError(f"files 항목에 필수 키가 누락되었습니다: {', '.join(missing)}")
        file_id = entry["file_id"]
        if not isinstance(file_id, str) or not file_id.strip():
            raise ValueError(f"files 항목의 file_id가 올바르지 않습니다: {file_id!r}")
        if file_id in seen_file_ids:
            raise ValueError(f"files에 중복된 file_id가 있습니다: {file_id}")
        seen_file_ids.add(file_id)
        if entry["selected"] is not True:
            raise ValueError(f"미선택 파일(selected=False)은 LLM에 전송할 수 없습니다: {file_id}")

    seen_excerpt_ids: set[str] = set()
    for idx, excerpt in enumerate(request["excerpts"]):
        if not isinstance(excerpt, dict):
            raise ValueError(f"excerpts[{idx}] 항목은 dict여야 합니다.")
        missing = [k for k in ("file_id", "text", "error") if k not in excerpt]
        if missing:
            raise ValueError(f"excerpts[{idx}] 항목에 필수 키가 누락되었습니다: {', '.join(missing)}")
        file_id = excerpt["file_id"]
        if not isinstance(file_id, str) or not file_id.strip():
            raise ValueError(f"excerpts[{idx}]의 file_id가 올바르지 않습니다: {file_id!r}")
        if excerpt["error"] is not None:
            raise ValueError(f"읽기 실패한 본문은 LLM에 전송할 수 없습니다 ({file_id}): {excerpt['error']}")
        if file_id not in seen_file_ids:
            raise ValueError(f"excerpts에 선택 파일 목록에 없는 file_id가 있습니다: {file_id}")
        if file_id in seen_excerpt_ids:
            raise ValueError(f"excerpts에 중복된 file_id가 있습니다: {file_id}")
        seen_excerpt_ids.add(file_id)


def _print_llm_request_preview(request: LLMRequest) -> None:
    """전송될 메타데이터, 출력 폴더 구조, 본문 발췌를 출력한다."""
    print("[LLM 전송 내용 미리보기]")
    print("전송 파일 목록:")
    for file in request["files"]:
        rel_path = _sanitize_text(file["rel_path"])
        mtime = _sanitize_text(file["mtime"])
        print(f"- {file['file_id']}: {rel_path} ({file['size_bytes']} bytes, {mtime})")
    if request["output_dirs"]:
        dirs_text = ", ".join(_sanitize_text(d) for d in request["output_dirs"])
        print(f"기존 결과 하위 폴더: {dirs_text}")
    else:
        print("기존 결과 하위 폴더: 없음")
    if request["excerpts"]:
        print("전송할 문서 본문:")
        for excerpt in request["excerpts"]:
            print(f"- {excerpt['file_id']}: {_sanitize_text(excerpt['text'])}")
    else:
        print("전송할 문서 본문: 없음")


def select_files(files: list[ScannedFile]) -> list[ScannedFile]:
    """탐색 목록 -> 체크박스 선택을 반영한 새 목록(동일 ID/순서).

    TODO: selected만 변경, 취소는 모든 selected=False. 원본 목록은 수정하지 않는다.
    """
    raise NotImplementedError("TODO: CLI select_files")


def confirm_llm_request(request: LLMRequest) -> bool:
    """전송할 메타데이터/본문 -> 사용자 동의 여부."""
    _validate_llm_request(request)
    if not request["files"]:
        print("전송할 선택 파일이 없습니다. LLM 요청을 취소합니다.")
        return False

    _print_llm_request_preview(request)
    for attempt in range(_MAX_CONFIRM_RETRIES + 1):
        try:
            raw = input("위 내용을 LLM에 전송하시겠습니까? (y/n): ")
        except (EOFError, KeyboardInterrupt):
            print("\n입력이 중단되어 LLM 전송을 취소합니다.")
            return False
        answer = raw.strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        if attempt < _MAX_CONFIRM_RETRIES:
            remaining = _MAX_CONFIRM_RETRIES - attempt
            print(f"y/yes 또는 n/no로 입력해주세요. (남은 재시도: {remaining}회)")

    print("잘못된 입력이 3회 초과되어 LLM 전송을 거절합니다.")
    return False


def review_plan(plan: Plan) -> Plan:
    """미승인 계획 -> 항목별 승인/제외 및 목적지 수정이 반영된 새 계획.

    TODO: 원본→목적지/이름 변경 표시. 수정 후 workflow.prepare_review 재호출.
    TODO: 재검토한 최종 경로만 승인. 취소 시 모든 approved=False.
    move는 모드 선택 시와 최종 실행 직전 executor.MOVE_WARNING 확인.
    """
    raise NotImplementedError("TODO: CLI review_plan")


def run_cli(source_root: str, output_root: str) -> None:
    """두 절대 루트 -> CLI 상호작용. TODO: ARCHITECTURE의 호출 순서 연결.

    스캔/선택 → 규칙 또는 동의한 LLM 요청 → 계획 → 검토 → 실행.
    계획 저장/불러오기, 기록 기반 재개/되돌리기도 같은 핵심 함수를 호출한다.
    """
    raise NotImplementedError("TODO: CLI 전체 흐름 연결")
