"""Role A/D: CLI 입출력. 함수 내부에서 분류/파일 실행 알고리즘을 만들지 않는다."""

import copy
from typing import Any

import workflow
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
        print(f"- {file['file_id']}: {rel_path} ({file['size_bytes']} bytes, {file['mtime']})")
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

    print(f"잘못된 입력이 {_MAX_CONFIRM_RETRIES}회 초과되어 LLM 전송을 거절합니다.")
    return False


def _validate_review_plan(plan: Any) -> None:
    """review_plan 진입 시 최상위 Plan 구조만 확인한다 (세부 검증은 workflow에 위임)."""
    if not isinstance(plan, dict):
        raise ValueError("정리 계획(Plan)은 dict여야 합니다.")
    for key in ("files", "items"):
        if key not in plan:
            raise ValueError(f"정리 계획(Plan)에 필수 키가 누락되었습니다: {key}")
        if not isinstance(plan[key], list):
            raise ValueError(f"정리 계획(Plan)의 '{key}' 항목은 list여야 합니다.")


def _reset_approvals(plan: Plan) -> Plan:
    """입력 객체를 변경하지 않고 모든 항목의 approved를 False로 초기화한 새 Plan을 반환한다."""
    copied = copy.deepcopy(plan)
    for item in copied["items"]:
        item["approved"] = False
    return copied


def _parse_item_index(token: str, count: int) -> int | None:
    """1-based 번호 문자열을 0-based 인덱스로 변환한다. 잘못된 값이면 None."""
    try:
        index = int(token)
    except ValueError:
        return None
    if 1 <= index <= count:
        return index - 1
    return None


def _print_review_usage() -> None:
    """허용된 검토 명령어 형식을 안내한다."""
    print("명령어 형식: a <번호|all> | d <번호|all> | e <번호> <새_목적지> | done | cancel")


def _print_plan_review(plan: Plan) -> None:
    """정리 전후 경로와 이름 변경, 승인 상태를 표 형태로 출력한다."""
    files_by_id = {file["file_id"]: file for file in plan["files"]}
    print("[정리 계획 검토]")
    if any(item["action"] == "move" for item in plan["items"]):
        print("주의: 실제 파일 이동(move) 항목이 포함되어 있습니다.")
    for idx, item in enumerate(plan["items"], 1):
        mark = "[x]" if item["approved"] else "[ ]"
        src_file = files_by_id.get(item["file_id"])
        src_rel = src_file["rel_path"] if src_file is not None else item["file_id"]
        src_name = src_rel.rsplit("/", 1)[-1]
        dst_rel = item["target_rel_path"]
        dst_name = dst_rel.rsplit("/", 1)[-1]
        rename_tag = " [이름 변경]" if src_name != dst_name else ""
        print(
            f"{idx}. {mark} ({item['plan_id']}) {_sanitize_text(src_rel)} -> "
            f"{_sanitize_text(dst_rel)} [{item['action']}]{rename_tag} | 사유: {_sanitize_text(item['reason'])}"
        )


def review_plan(plan: Plan) -> Plan:
    """미승인 계획 -> 항목별 승인/제외 및 목적지 수정이 반영된 새 계획."""
    _validate_review_plan(plan)
    current = _reset_approvals(plan)
    if not current["items"]:
        print("검토할 정리 계획 항목이 없습니다.")
        return current

    _print_plan_review(current)
    _print_review_usage()
    while True:
        try:
            raw = input("검토 명령 입력: ")
        except (EOFError, KeyboardInterrupt):
            print("\n검토가 취소되어 모든 항목을 미승인 처리합니다.")
            return _reset_approvals(current)

        parts = raw.strip().split(maxsplit=2)
        if not parts:
            _print_review_usage()
            continue

        cmd = parts[0].lower()
        if cmd in ("a", "d"):
            if len(parts) != 2:
                _print_review_usage()
                continue
            approved = cmd == "a"
            if parts[1].lower() == "all":
                for item in current["items"]:
                    item["approved"] = approved
            else:
                item_idx = _parse_item_index(parts[1], len(current["items"]))
                if item_idx is None:
                    _print_review_usage()
                    continue
                current["items"][item_idx]["approved"] = approved
        elif cmd == "e":
            if len(parts) != 3 or not parts[2].strip():
                _print_review_usage()
                continue
            item_idx = _parse_item_index(parts[1], len(current["items"]))
            if item_idx is None:
                _print_review_usage()
                continue
            candidate = copy.deepcopy(current)
            candidate["items"][item_idx]["target_rel_path"] = parts[2].strip()
            try:
                current = _reset_approvals(workflow.prepare_review(candidate))
            except (ValueError, NotImplementedError) as error:
                print(f"목적지 수정 실패: {error}")
                continue
            print("목적지가 수정되어 경로·충돌을 재검증하고 승인을 초기화했습니다.")
            _print_plan_review(current)
        elif cmd == "done":
            if len(parts) != 1:
                _print_review_usage()
                continue
            return current
        elif cmd == "cancel":
            if len(parts) != 1:
                _print_review_usage()
                continue
            return _reset_approvals(current)
        else:
            _print_review_usage()


def run_cli(source_root: str, output_root: str) -> None:
    """두 절대 루트 -> CLI 상호작용. TODO: ARCHITECTURE의 호출 순서 연결.

    스캔/선택 → 규칙 또는 동의한 LLM 요청 → 계획 → 검토 → 실행.
    계획 저장/불러오기, 기록 기반 재개/되돌리기도 같은 핵심 함수를 호출한다.
    """
    raise NotImplementedError("TODO: CLI 전체 흐름 연결")
