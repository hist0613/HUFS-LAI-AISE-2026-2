"""Role A/D: CLI 입출력. 함수 내부에서 분류/파일 실행 알고리즘을 만들지 않는다."""

import copy
import json
import os
import traceback
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import classifier
import content
import executor
import journal
import planner
import safety
import scanner
import workflow
from models import Action, Excerpt, JournalEntry, LLMRequest, Plan, ScannedFile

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
    # 선택 상태는 파일별 복사본에 반영한다.
    result = [file.copy() for file in files]
    while result:
        for number, file in enumerate(result, start=1):
            mark = "x" if file["selected"] else " "
            print(f"{number:>3}. [{mark}] {file['rel_path']!r}")
        try:
            command = input("파일 번호 | a/all 전체 선택 | done 확정 | q 취소: ").strip()
        except (EOFError, KeyboardInterrupt):
            command = "q"
        if not command:
            print("확정하려면 done, 취소하려면 q를 입력하세요.")
            continue
        lowered = command.casefold()
        if lowered == "done":
            break
        if lowered == "q":
            for file in result:
                file["selected"] = False
            break
        if lowered in ("a", "all"):
            for file in result:
                file["selected"] = True
            print("전체 파일을 선택했습니다.")
            continue
        try:
            index = int(command) - 1
        except ValueError:
            index = -1
        if 0 <= index < len(result):
            result[index]["selected"] = not result[index]["selected"]
        else:
            print("목록에 있는 파일 번호, a/all, done, q 중 하나를 입력하세요.")
    return result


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
    if not all(isinstance(plan.get(key), str) for key in ("source_root", "output_root")):
        raise ValueError("정리 계획의 원본과 결과 폴더가 필요합니다.")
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
    print(f"Source  {_sanitize_text(plan['source_root'])}\nTarget  {_sanitize_text(plan['output_root'])}")
    proposed = {item["file_id"] for item in plan["items"]}
    for file in plan["files"]:
        if file["file_id"] not in proposed:
            print(f"[분류 보류] {_sanitize_text(file['rel_path'])}")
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
    _print_plan_review(current)
    if not current["items"]:
        print("검토할 정리 계획 항목이 없습니다.")
        return current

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
            _print_plan_review(current)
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


def run_plan(path: str, journal_path: str) -> None:
    """기존 분류기 없이 Plan JSON의 제안 목록을 미리보고 한 번 승인한다."""
    import json
    from pathlib import Path
    import executor

    plan = json.loads(Path(path).read_text(encoding="utf-8-sig"))

    def confirm(preview: str) -> bool:
        print(f"원본: {_sanitize_text(plan['source_root'])}\n결과: {_sanitize_text(plan['output_root'])}")
        print(f"미리보기 폴더: {preview}")
        if plan["items"][0]["action"] == "move":
            print(executor.MOVE_WARNING)
        return input(f"위 계획 {len(plan['items'])}건 전체를 실행할까요? [y/N] ").strip().lower() == "y"

    entries = executor.review_and_execute(plan, journal_path, confirm)
    print(f"{len(entries)}건 완료. 기록: {journal_path}" if entries else "실행한 항목이 없습니다.")

def _prompt_yes_no(prompt: str, *, default: bool = False) -> bool:
    """간단한 y/n 확인 입력을 받는다."""
    answer = input(prompt).strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def _prompt_choice(prompt: str, options: tuple[str, ...], default: str) -> str:
    """허용된 선택지 중 하나를 입력받는다."""
    while True:
        value = input(prompt).strip().lower() or default
        if value in options:
            return value
        print(f"허용된 값({', '.join(options)}) 중 하나를 입력해주세요.")


def _prompt_scan_options() -> tuple[int | None, tuple[str, ...]]:
    """탐색 깊이(max_depth)와 제외 폴더(exclude_dirs)를 입력받는다."""
    while True:
        raw_depth = input("탐색 최대 깊이 (엔터=무제한): ").strip()
        if not raw_depth:
            max_depth: int | None = None
            break
        try:
            max_depth = int(raw_depth)
            break
        except ValueError:
            print("정수를 입력해주세요.")
    raw_excludes = input("제외할 상대 폴더 (쉼표 구분, 엔터=없음): ").strip()
    excludes = tuple(item.strip() for item in raw_excludes.split(",") if item.strip())
    return max_depth, excludes


def _confirm_move_warning(stage_prompt: str) -> bool:
    """실제 이동(move) 경고 문구를 표시하고 동의를 확인한다."""
    print(executor.MOVE_WARNING)
    return _prompt_yes_no(stage_prompt, default=False)


def _excerpt_selection(files: list[ScannedFile]) -> list[str]:
    by_number = {str(index): file for index, file in enumerate(files, 1) if file["selected"]}
    selected_ids = [file["file_id"] for file in by_number.values()]
    for number, file in by_number.items():
        print(f"{number}. {_sanitize_text(file['rel_path'])} ({_sanitize_text(file['file_id'])})")
    while True:
        tokens = input("본문을 읽을 파일 번호 또는 file_id (공백 구분, 엔터=선택 파일 전체): ").split()
        if not tokens:
            return selected_ids
        ids = [by_number[token]["file_id"] if token in by_number else token for token in tokens]
        if all(file_id in selected_ids for file_id in ids):
            return list(dict.fromkeys(ids))
        print("위 목록에 표시된 파일 번호 또는 file_id를 입력해주세요.")


def _prepare_llm_request(
    source_root: str, output_root: str, files: list[ScannedFile]
) -> LLMRequest | None:
    """허용 시에만 본문을 추출하고 미리보기 동의 후 LLMRequest를 반환한다."""
    excerpts: list[Excerpt] = []
    if _prompt_yes_no("문서 본문 일부를 읽어 LLM에 전달할까요? (y/N): "):
        allowed_ids = _excerpt_selection(files)
        raw_chars = input("파일당 최대 추출 글자 수 (기본 500): ").strip()
        max_chars = int(raw_chars) if raw_chars else 500
        excerpts = content.extract_excerpts(source_root, files, allowed_ids=allowed_ids, max_chars=max_chars)
        for excerpt in excerpts:
            if excerpt["error"] is not None:
                print(f"본문 읽기 건너뜀 ({excerpt['file_id']}): {_sanitize_text(excerpt['error'])}")
    request = content.build_llm_request(files, output_root, excerpts)
    if not confirm_llm_request(request):
        print("LLM 전송이 취소되었습니다.")
        return None
    return request


def _print_entries(entries: list[JournalEntry]) -> None:
    """실행·원복 기록 목록을 출력한다."""
    if not entries:
        print("실행 기록이 없습니다.")
        return
    for entry in entries:
        msg = f" | {_sanitize_text(entry['message'])}" if entry["message"] else ""
        print(
            f"[{entry['seq_no']}] {entry['status']} {entry['file_id']} "
            f"({_sanitize_text(entry['dst_abs_path'])}){msg}"
        )


def _confirm_reviewed_move(plan: Plan, count: int) -> bool:
    print(f"Source  {_sanitize_text(plan['source_root'])}\nTarget  {_sanitize_text(plan['output_root'])}")
    return _confirm_move_warning(f"최종 확인: 승인한 파일 {count}개를 실제 이동할까요? (y/N): ")


def _execute_reviewed_plan(reviewed: Plan) -> None:
    """검토 완료된 계획의 승인 항목을 한 트랜잭션으로 실행한다."""
    approved_items = [item for item in reviewed["items"] if item["approved"]]
    if not approved_items:
        print("승인된 항목이 없어 실행하지 않습니다.")
        return
    action = approved_items[0]["action"]
    move_confirmed = False
    if action == "symlink":
        safety.check_symlink_permission(reviewed["output_root"])
    elif action == "move":
        if not _confirm_reviewed_move(reviewed, len(approved_items)):
            print("실행이 취소되었습니다.")
            return
        move_confirmed = True

    raw_journal = input("실행 기록(JSONL) 저장 경로 (엔터=결과 폴더 또는 가장 가까운 상위 폴더): ").strip()
    if raw_journal:
        journal_path = str(Path(raw_journal).resolve())
    else:
        journal_path = executor.default_journal_path(reviewed["output_root"])
        print(f"실행 기록 자동 저장 경로: {journal_path}")
    try:
        entries = executor.execute_plan(reviewed, journal_path, move_confirmed=move_confirmed)
    except (ValueError, OSError) as error:
        print(f"실행 중 오류 발생: {error}")
        print(f"이 계획의 변경과 기록은 함께 커밋됩니다. 실행 기록 경로: {journal_path}")
        return
    _print_entries(entries)


def _llm_error_log_path() -> Path:
    """LLM 분류 실패 상세 로그 파일 경로를 반환한다."""
    return Path(__file__).resolve().parent / "logs" / "llm-errors.log"


def _write_llm_failure_log(
    error: BaseException,
    *,
    endpoint: str,
    model: str,
    request: LLMRequest,
) -> Path | None:
    """LLM 분류 실패 원인과 진단 정보를 별도 로그 파일에 기록한다."""
    log_path = _llm_error_log_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        detail = classifier.get_last_failure_detail()
        files_summary = [f"{file['file_id']}: {file['rel_path']}" for file in request["files"]]
        record = "\n".join([
            f"=== {datetime.now(timezone.utc).isoformat()} ===",
            f"error: {type(error).__name__}: {error}",
            f"endpoint: {endpoint or '(환경변수/기본값)'}",
            f"model: {model or '(환경변수/기본값)'}",
            f"files ({len(files_summary)}): {json.dumps(files_summary, ensure_ascii=False)}",
            f"detail: {json.dumps(detail, ensure_ascii=False)}",
            "traceback:",
            traceback.format_exc().rstrip(),
            "",
        ])
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(record + "\n")
        return log_path
    except OSError:
        return None


def _handle_organize(
    source_root: str,
    output_root: str,
    *,
    modified_from: date | datetime | None,
    modified_to: date | datetime | None,
    extensions: tuple[str, ...],
) -> None:
    """탐색 -> 선택 -> 분류 -> 검토 -> 저장/실행 흐름을 수행한다."""
    max_depth, exclude_dirs = _prompt_scan_options()
    scanned = scanner.scan_files(
        source_root,
        max_depth=max_depth,
        exclude_dirs=exclude_dirs,
        modified_from=modified_from,
        modified_to=modified_to,
        extensions=extensions,
    )
    selected_files = select_files(scanned)
    if not any(file["selected"] for file in selected_files):
        print("선택된 파일이 없습니다.")
        return

    action: Action = _prompt_choice("실행 방식 선택 (symlink/move, 기본 symlink): ", ("symlink", "move"), "symlink")  # type: ignore[assignment]
    if action == "move" and not _confirm_move_warning("실제 파일 이동(move) 모드를 계속 진행하시겠습니까? (y/N): "):
        print("실행이 취소되었습니다.")
        return

    request = _prepare_llm_request(source_root, output_root, selected_files)
    if request is None:
        return
    endpoint = input("LLM 엔드포인트 (엔터=기본값): ").strip()
    model = input("LLM 모델 (엔터=기본값): ").strip()

    try:
        plan = workflow.create_plan(
            source_root, output_root, selected_files,
            action=action, request=request, endpoint=endpoint, model=model,
        )
    except (RuntimeError, ValueError) as error:
        log_path = _write_llm_failure_log(error, endpoint=endpoint, model=model, request=request)
        print(f"LLM 분류 실패: {_sanitize_text(str(error))}")
        if log_path is not None:
            print(f"상세 오류 로그: {log_path}")
        return

    reviewed = review_plan(plan)
    save_path = input("계획을 JSON 파일로 저장할 경로 (엔터=건너뛰기): ").strip()
    if save_path:
        planner.save_plan(reviewed, str(Path(save_path).resolve()))
    _execute_reviewed_plan(reviewed)


def _handle_load_plan() -> None:
    """저장된 계획을 불러와 재검증·재검토 후 실행한다."""
    plan_path = str(Path(input("불러올 계획(JSON) 경로: ").strip()).resolve())
    prepared = workflow.prepare_review(planner.load_plan(plan_path))
    _execute_reviewed_plan(review_plan(prepared))


def _handle_resume() -> None:
    """완료 기록은 조회만 하고, 기록이 없으면 계획을 다시 검토·승인한다."""
    plan_path = str(Path(input("재개할 계획(JSON) 경로: ").strip()).resolve())
    journal_path = str(Path(input("기존 실행 기록(JSONL) 경로: ").strip()).resolve())
    loaded = planner.load_plan(plan_path)
    if os.path.lexists(journal_path):
        executor.resume_job(loaded, journal_path)
        _print_entries(journal.read_entries(journal_path))
        print("이미 완료된 작업입니다. 중복 실행하지 않습니다.")
        return
    print("커밋 기록이 없습니다. 실행할 계획을 다시 검토하고 승인하세요.")
    reviewed = review_plan(workflow.prepare_review(loaded))
    approved_items = [item for item in reviewed["items"] if item["approved"]]
    if not approved_items:
        print("승인된 항목이 없어 실행하지 않습니다.")
        return
    move_confirmed = False
    if approved_items[0]["action"] == "move":
        if not _confirm_reviewed_move(reviewed, len(approved_items)):
            print("재개가 취소되었습니다.")
            return
        move_confirmed = True
    try:
        _print_entries(executor.resume_job(reviewed, journal_path, move_confirmed=move_confirmed))
    except (ValueError, OSError) as error:
        print(f"재개 중 오류 발생: {error}")
        print(f"이 계획의 변경과 기록은 함께 커밋됩니다. 실행 기록 경로: {journal_path}")


def _handle_history_and_rollback() -> None:
    """실행 기록을 조회하고 원할 경우 보수적 되돌리기를 실행한다."""
    journal_path = str(Path(input("조회할 실행 기록(JSONL) 경로: ").strip()).resolve())
    entries = journal.read_entries(journal_path)
    _print_entries(entries)
    if entries and _prompt_yes_no("이 실행 기록을 되돌릴까요? (y/N): "):
        undone = executor.rollback_job(journal_path)
        _print_entries(undone)
        if any(entry["status"] == "CONFLICT" for entry in undone):
            print("충돌(CONFLICT) 항목은 외부 변경을 보존하기 위해 삭제하지 않았습니다.")


def run_cli(
    source_root: str,
    output_root: str,
    *,
    modified_from: date | datetime | None = None,
    modified_to: date | datetime | None = None,
    extensions: tuple[str, ...] = (),
) -> None:
    """두 절대 루트와 선택적인 스캔 필터 -> CLI 상호작용."""
    src = str(Path(source_root).resolve())
    dst = str(Path(output_root).resolve())
    safety.validate_roots(src, dst)
    while True:
        print("1) 새로 정리  2) 계획 불러오기  3) 중단 작업 재개  4) 이력 조회/원복  q) 종료")
        try:
            choice = input("작업 선택 (1/2/3/4/q): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n작업을 중단합니다.")
            return
        if choice == "q":
            return
        try:
            if choice == "1":
                _handle_organize(
                    src, dst, modified_from=modified_from, modified_to=modified_to, extensions=extensions
                )
            elif choice == "2":
                _handle_load_plan()
            elif choice == "3":
                _handle_resume()
            elif choice == "4":
                _handle_history_and_rollback()
            else:
                print("1, 2, 3, 4, q 중 하나를 입력해주세요.")
        except (EOFError, KeyboardInterrupt):
            print("\n현재 작업을 취소하고 메인 메뉴로 돌아갑니다.")
        except NotImplementedError as error:
            print(f"미구현 기능 안내: {error}")
        except (ValueError, OSError, RuntimeError) as error:
            print(f"작업 중 오류가 발생해 취소했습니다: {_sanitize_text(str(error))}")
