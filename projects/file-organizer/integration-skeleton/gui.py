"""Role D: tkinter 기본 화면과 이벤트 자리. 처리 로직은 공통 핵심 모듈에 둔다."""

from __future__ import annotations

import copy
import os
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any
from uuid import uuid4

import content
import executor
import journal
import planner
import safety
import scanner
import workflow
from folder_preview import show_folder_preview
from models import Action, ExecutionResult, Excerpt, JournalEntry, LLMRequest, Plan, ScannedFile
from replay import read_replay_entries, replay_steps, show_replay


def _default_state() -> dict[str, Any]:
    """GUI 상태 초기값을 생성한다."""
    return {
        "files": [],
        "plan": None,
        "entries": [],
        "jobs": [],
        "execution_error": "",
        "max_depth": None,
        "exclude_dirs": (),
        "action": "symlink",
        "allow_excerpts": False,
        "allowed_excerpt_ids": None,
        "max_chars": 500,
        "endpoint": "",
        "model": "",
        "confirm_callback": None,
        "llm_confirm_callback": None,
        "journal_path": "",
        "last_notice": "",
    }


_STATE: dict[str, Any] = _default_state()


def reset_state() -> None:
    """GUI 상태를 초기 상태로 되돌린다."""
    _STATE.clear()
    _STATE.update(_default_state())


def get_state() -> dict[str, Any]:
    """현재 GUI 상태 딕셔너리를 반환한다."""
    return _STATE


def _confirm_move(message: str = executor.MOVE_WARNING) -> bool:
    callback = _STATE["confirm_callback"]
    return bool(callback and callback(message))


def configure_options(
    *,
    max_depth: int | None = None,
    exclude_dirs: tuple[str, ...] = (),
    action: Action = "symlink",
    allow_excerpts: bool = False,
    allowed_excerpt_ids: list[str] | None = None,
    max_chars: int = 500,
    endpoint: str = "",
    model: str = "",
    confirm_callback: Callable[[str], bool] | None = None,
    llm_confirm_callback: Callable[[LLMRequest], bool] | None = None,
    journal_path: str | None = None,
) -> None:
    """탐색·분류·실행 옵션을 설정한다. move 모드는 선택 시 1차 경고 확인을 거친다."""
    if confirm_callback is not None:
        _STATE["confirm_callback"] = confirm_callback
    if llm_confirm_callback is not None:
        _STATE["llm_confirm_callback"] = llm_confirm_callback
    if journal_path is not None:
        _STATE["journal_path"] = journal_path

    chosen_action: Action = action
    if action == "move" and not _confirm_move():
        chosen_action = "symlink"

    _STATE["max_depth"] = max_depth
    _STATE["exclude_dirs"] = tuple(exclude_dirs)
    _STATE["action"] = chosen_action
    _STATE["allow_excerpts"] = allow_excerpts
    _STATE["allowed_excerpt_ids"] = list(allowed_excerpt_ids) if allowed_excerpt_ids is not None else None
    _STATE["max_chars"] = max_chars
    _STATE["endpoint"] = endpoint
    _STATE["model"] = model

import folder_config
from folder_settings import FolderSettings
from watch_panel import WatchWindow
from app_session import AppSession
from background_ui import BackgroundUI
from ui_tooltip import Tooltip


def on_scan(source_root: str) -> None:
    """절대 원본 경로 -> 파일 체크 목록 갱신 및 기존 계획 폐기."""
    if not source_root.strip():
        raise ValueError("원본 폴더 경로를 입력하세요.")
    resolved = str(Path(source_root).resolve())
    scanned = scanner.scan_files(resolved, max_depth=_STATE["max_depth"], exclude_dirs=_STATE["exclude_dirs"])
    _STATE["files"] = [copy.deepcopy(file) for file in scanned]
    _STATE["plan"] = None


def toggle_file_selection(file_id: str) -> bool:
    """파일 선택 상태를 반전하고 기존 계획과 승인을 즉시 폐기한다."""
    for file in _STATE["files"]:
        if file["file_id"] == file_id:
            file["selected"] = not file["selected"]
            _STATE["plan"] = None
            return bool(file["selected"])
    raise ValueError(f"찾을 수 없는 file_id입니다: {file_id}")


def toggle_folder_selection(folder_rel_path: str) -> bool:
    """폴더 하위 파일들의 선택 상태를 일괄 토글하고 기존 계획을 폐기한다."""
    prefix = folder_rel_path.strip("/")
    targets = [
        file
        for file in _STATE["files"]
        if file["rel_path"] == prefix or file["rel_path"].startswith(prefix + "/")
    ]
    if not targets:
        raise ValueError(f"찾을 수 없는 폴더입니다: {folder_rel_path}")
    next_state = not all(file["selected"] for file in targets)
    for file in targets:
        file["selected"] = next_state
    _STATE["plan"] = None
    return next_state


def select_all_files(selected: bool) -> int:
    """모든 파일의 선택 상태를 일괄 변경하고 기존 계획을 폐기한다."""
    for file in _STATE["files"]:
        file["selected"] = selected
    _STATE["plan"] = None
    return len(_STATE["files"]) if selected else 0


def move_item_to_folder(plan_id: str, target_folder_rel_path: str) -> Plan:
    """드래그앤드랍으로 지정한 대상 폴더에 맞춰 목적지 경로를 수정하고 재검증한다."""
    plan: Plan | None = _STATE["plan"]
    if plan is None:
        raise ValueError("먼저 계획 미리보기를 생성하세요.")
    folder = target_folder_rel_path.strip().strip("/")
    for item in plan["items"]:
        if item["plan_id"] == plan_id:
            filename = item["target_rel_path"].rsplit("/", 1)[-1]
            new_target = filename if folder in ("", ".") else f"{folder}/{filename}"
            return edit_item_target(plan_id, new_target)
    raise ValueError(f"찾을 수 없는 plan_id입니다: {plan_id}")


def select_files_by_filter(*, since_mtime: str = "", query: str = "") -> int:
    """기준 수정일(since_mtime)과 경로 검색어(query)에 맞는 파일만 선택한다."""
    normalized_query = query.strip().lower()
    count = 0
    for file in _STATE["files"]:
        matched = True
        if since_mtime and file["mtime"] < since_mtime:
            matched = False
        if normalized_query and normalized_query not in file["rel_path"].lower():
            matched = False
        file["selected"] = matched
        if matched:
            count += 1
    _STATE["plan"] = None
    return count


def on_preview(source_root: str, output_root: str) -> None:
    """두 절대 루트 -> 미승인 계획 생성 및 상태 저장."""
    if not source_root.strip() or not output_root.strip():
        raise ValueError("원본 폴더와 결과 폴더 경로를 모두 입력하세요.")
    files: list[ScannedFile] = _STATE["files"]
    selected = [file for file in files if file["selected"]]
    if not selected:
        raise ValueError("정리할 파일을 하나 이상 선택하세요.")

    src = str(Path(source_root).resolve())
    dst = str(Path(output_root).resolve())
    safety.validate_roots(src, dst)

    excerpts: list[Excerpt] = []
    if _STATE["allow_excerpts"]:
        allowed_ids = _STATE["allowed_excerpt_ids"] or [file["file_id"] for file in selected]
        excerpts = content.extract_excerpts(
            src, files, allowed_ids=allowed_ids, max_chars=_STATE["max_chars"]
        )
    request = content.build_llm_request(files, dst, excerpts)
    llm_cb = _STATE["llm_confirm_callback"]
    if llm_cb is None or not llm_cb(request):
        _STATE["plan"] = None
        return

    _STATE["plan"] = workflow.create_plan(
        src,
        dst,
        files,
        action=_STATE["action"],
        request=request,
        endpoint=_STATE["endpoint"],
        model=_STATE["model"],
    )
    _STATE["execution_error"] = execution_error(_STATE["plan"])
    _STATE["last_notice"] = ("분류 완료 · 실행 불가: " + _STATE["execution_error"]
                             if _STATE["execution_error"] else "분류 완료. 실행할 항목을 승인하세요.")


def execution_error(plan: Plan) -> str:
    """실행 환경 문제를 분류 실패로 처리하지 않고 별도로 표시한다."""
    try:
        safety.check_execution_support(plan)
    except (OSError, ValueError, RuntimeError) as error:
        return str(error)
    return ""


def _current_action() -> Action:
    plan: Plan | None = _STATE["plan"]
    return plan["items"][0]["action"] if plan and plan["items"] else _STATE["action"]


def _select_execution_action(action: Action) -> None:
    if action == _current_action():
        return
    if action == "move" and not _confirm_move():
        _STATE["last_notice"] = "원본 파일 이동 선택을 취소했습니다."
        return

    plan: Plan | None = _STATE["plan"]
    if plan and plan["items"]:
        prepared = workflow.prepare_review({
            **plan, "items": [{**item, "action": action} for item in plan["items"]],
        })
        error = execution_error(prepared)
        _STATE["plan"] = prepared
        _STATE["execution_error"] = error
        _STATE["last_notice"] = (f"실행 불가 · {error}" if error else
                                 "실행 방식을 변경했습니다. 목적지를 확인하고 실행할 파일을 다시 승인하세요.")
    else:
        _STATE["last_notice"] = "실행 방식을 변경했습니다. 계획을 미리보려면 파일을 선택하세요."
    _STATE["action"] = action


def record_execution_results(results: list[ExecutionResult]) -> None:
    """자동 검토 창이 닫혀도 이번 세션의 Target별 기록 경로를 유지한다."""
    jobs = {job["journal_path"]: job for job in _STATE["jobs"]}
    for result in results:
        jobs[result["journal_path"]] = copy.deepcopy(result)
    _STATE["jobs"] = list(jobs.values())


def toggle_item_approval(plan_id: str) -> bool:
    """현재 계획 항목의 승인 여부를 토글한다."""
    plan: Plan | None = _STATE["plan"]
    if plan is None:
        raise ValueError("먼저 계획 미리보기를 생성하세요.")
    for item in plan["items"]:
        if item["plan_id"] == plan_id:
            item["approved"] = not item["approved"]
            return bool(item["approved"])
    raise ValueError(f"찾을 수 없는 plan_id입니다: {plan_id}")


def edit_item_target(plan_id: str, new_target_rel_path: str) -> Plan:
    """목적지 수정 시 workflow.prepare_review로 재검증하고 모든 승인을 초기화한다."""
    plan: Plan | None = _STATE["plan"]
    if plan is None:
        raise ValueError("먼저 계획 미리보기를 생성하세요.")
    candidate = copy.deepcopy(plan)
    for item in candidate["items"]:
        if item["plan_id"] == plan_id:
            item["target_rel_path"] = new_target_rel_path
            prepared = workflow.prepare_review(candidate)
            for prepared_item in prepared["items"]:
                prepared_item["approved"] = False
            _STATE["plan"] = prepared
            _STATE["execution_error"] = execution_error(prepared)
            return prepared
    raise ValueError(f"찾을 수 없는 plan_id입니다: {plan_id}")


def save_current_plan(path: str) -> None:
    """현재 계획을 JSON 파일로 저장한다."""
    plan: Plan | None = _STATE["plan"]
    if plan is None:
        raise ValueError("저장할 계획이 없습니다.")
    planner.save_plan(plan, str(Path(path).resolve()))


def load_saved_plan(path: str) -> Plan:
    """저장된 계획을 불러온 뒤 workflow.prepare_review로 재검증하고 미승인 상태로 반영한다."""
    loaded = planner.load_plan(str(Path(path).resolve()))
    prepared = workflow.prepare_review(loaded)
    for item in prepared["items"]:
        item["approved"] = False
    _STATE["plan"] = prepared
    _STATE["execution_error"] = execution_error(prepared)
    return prepared


def _require_journal_path(path: str | None = None) -> str:
    """실행 기록(JSONL) 경로를 확인하고 절대 경로를 반환한다."""
    raw = (_STATE["journal_path"] if path is None else path).strip()
    if not raw:
        raise ValueError("실행 기록(JSONL) 경로를 입력하세요.")
    return str(Path(raw).resolve())


def on_execute(*, new_journal: bool = False) -> None:
    """화면의 승인 계획 -> 실행 결과 표시 및 중복 실행 방지."""
    plan: Plan | None = _STATE["plan"]
    if plan is None or not any(item["approved"] for item in plan["items"]):
        _STATE["last_notice"] = "승인된 계획 항목이 없어 실행하지 않습니다."
        return

    approved_items = [item for item in plan["items"] if item["approved"]]
    action = approved_items[0]["action"]
    move_confirmed = False
    if action == "symlink":
        safety.check_symlink_permission(plan["output_root"])
    elif action == "move":
        warning = (
            f"승인한 파일 {len(approved_items)}개를 실제 이동할까요?\n"
            f"Source  {plan['source_root']}\nTarget  {plan['output_root']}\n\n"
            f"{executor.MOVE_WARNING}"
        )
        if not _confirm_move(warning):
            _STATE["last_notice"] = "실제 이동(move) 최종 확인이 취소되었습니다."
            return
        move_confirmed = True

    if new_journal:
        output = Path(plan["output_root"]).resolve()
        directory = next((path for path in (output, *output.parents) if path.is_dir()), output)
        journal_path = str(directory / f"japa-{uuid4().hex}.jsonl")
    else:
        journal_path = _require_journal_path()
    try:
        entries = executor.execute_plan(plan, journal_path, move_confirmed=move_confirmed)
    except (ValueError, OSError) as error:
        _STATE["last_notice"] = (
            f"실행 실패({error}). 이 계획은 TxF 단위로 처리됩니다. 완료 여부는 기록을 확인하세요: {journal_path}"
        )
        raise
    if entries:
        _STATE["journal_path"] = journal_path
        record_execution_results([ExecutionResult(
            output_root=plan["output_root"], journal_path=journal_path, job_id=entries[0]["job_id"],
            status="COMMITTED", entries=entries, message="",
        )])
    _STATE["entries"] = entries
    _STATE["plan"] = None
    _STATE["last_notice"] = f"실행 완료: {len(entries)}건"


def on_history() -> None:
    """사용자가 선택한 기록 -> 이력 표 반영 및 중단 작업 안내."""
    journal_path = _require_journal_path()
    entries = journal.read_entries(journal_path)
    _STATE["entries"] = entries
    if any(entry["status"] == "PENDING" for entry in entries):
        _STATE["last_notice"] = "완료되지 않은 상태의 기록입니다. 현재 TxF 기록인지 확인하세요. 자동 재개하지 않습니다."
    else:
        _STATE["last_notice"] = f"이력 {len(entries)}건을 조회했습니다."


def on_replay(parent: tk.Misc) -> None:
    """선택한 과거 작업의 JSONL을 읽고 리플레이 창을 연다."""
    selected = filedialog.askopenfilename(
        parent=parent, title="재생할 실행 기록 선택", filetypes=[("실행 기록", "*.jsonl")]
    )
    if selected:
        steps = replay_steps(read_replay_entries(str(Path(selected).absolute())))
        show_replay(parent, steps)



def resume_interrupted_job(plan_path: str, journal_path: str) -> list[JournalEntry]:
    """커밋된 작업은 조회만 하고, 기록 없는 작업은 미승인 계획으로 다시 연다."""
    loaded = planner.load_plan(str(Path(plan_path).resolve()))
    resolved_journal = _require_journal_path(journal_path)
    _STATE["journal_path"] = resolved_journal
    if not os.path.lexists(resolved_journal):
        _STATE["plan"] = workflow.prepare_review(loaded)
        _STATE["execution_error"] = execution_error(_STATE["plan"])
        _STATE["last_notice"] = "커밋 기록이 없습니다. 계획을 다시 검토하고 항목을 승인한 뒤 실행하세요."
        return []
    # 불러온 계획은 미승인이다. 기존 기록과 비교만 하며 파일을 다시 이동하지 않는다.
    executor.resume_job(loaded, resolved_journal)
    entries = journal.read_entries(resolved_journal)
    _STATE["entries"] = entries
    _STATE["last_notice"] = f"이미 완료된 작업 {len(entries)}건을 확인했습니다. 중복 실행하지 않습니다."
    return entries


def on_rollback() -> None:
    """선택된 실행 이력 -> 보수적 원복 및 충돌 안내."""
    journal_path = _require_journal_path()
    entries = executor.rollback_job(journal_path)
    _STATE["entries"] = entries
    for job in _STATE["jobs"]:
        if job["journal_path"] == journal_path:
            job.update(status="ROLLED_BACK", entries=job["entries"] + entries, message="")
    if any(entry["status"] == "CONFLICT" for entry in entries):
        _STATE["last_notice"] = "원복 중 외부 변경(CONFLICT) 항목이 발견되어 보존했습니다."
    else:
        _STATE["last_notice"] = f"되돌리기 완료: {len(entries)}건"


def _connect_live_gui(
    root: tk.Tk,
    source: tk.StringVar,
    output: tk.StringVar,
    files_view: ttk.Treeview,
    before: ttk.Treeview,
    after: ttk.Treeview,
    history: ttk.Treeview,
    buttons: dict[str, ttk.Button],
    status_var: tk.StringVar,
    invoke: Callable[[Callable[[], None]], None],
    *,
    auto_scan: bool = False,
) -> None:
    """실제 GUI 위젯에 상태 갱신, 폴더 트리 선택, 드래그앤드랍 이벤트를 연결한다."""
    configure_options(
        confirm_callback=lambda msg: messagebox.askyesno("확인", msg, parent=root),
        llm_confirm_callback=lambda req: messagebox.askyesno(
            "LLM 전송 확인",
            f"선택 파일 {len(req['files'])}건, 본문 {len(req['excerpts'])}건을 LLM에 전송할까요?",
            parent=root,
        ),
    )
    drag_start: tuple[str, int, int] | None = None
    action_var = tk.StringVar(root, value=_current_action())

    def clear(tree: ttk.Treeview) -> None:
        for row in tree.get_children():
            tree.delete(row)

    def refresh(*, keep_after_selection: bool = False) -> None:
        action_var.set(_current_action())
        selected_history = history.selection()
        selected_after = after.selection() if keep_after_selection else ()
        focused_after = after.focus() if keep_after_selection else ""
        for tree in (files_view, before, after, history):
            clear(tree)
        dir_nodes: dict[str, str] = {"": ""}
        for file in _STATE["files"]:
            parts = file["rel_path"].split("/")
            parent_iid = ""
            for depth in range(1, len(parts)):
                folder_rel = "/".join(parts[:depth])
                if folder_rel not in dir_nodes:
                    sub = [f for f in _STATE["files"] if f["rel_path"].startswith(folder_rel + "/")]
                    mark = "☑" if sub and all(f["selected"] for f in sub) else ("◐" if any(f["selected"] for f in sub) else "☐")
                    dir_nodes[folder_rel] = files_view.insert(
                        parent_iid, "end", iid=f"dir:{folder_rel}", values=(mark, parts[depth - 1]), open=True
                    )
                parent_iid = dir_nodes[folder_rel]
            files_view.insert(
                parent_iid, "end", iid=f"file:{file['file_id']}", values=("☑" if file["selected"] else "☐", parts[-1])
            )
        plan: Plan | None = _STATE["plan"]
        if plan is not None:
            files_map = {f["file_id"]: f["rel_path"] for f in plan["files"]}
            after_dirs: dict[str, str] = {"": ""}
            for item in plan["items"]:
                before.insert("", "end", text=files_map.get(item["file_id"], item["file_id"]))
                parts = item["target_rel_path"].split("/")
                parent_iid = ""
                for depth in range(1, len(parts)):
                    folder_rel = "/".join(parts[:depth])
                    if folder_rel not in after_dirs:
                        after_dirs[folder_rel] = after.insert(
                            parent_iid, "end", iid=f"adir:{folder_rel}", text=parts[depth - 1], open=True
                        )
                    parent_iid = after_dirs[folder_rel]
                mark = "☑ " if item["approved"] else "☐ "
                after.insert(parent_iid, "end", iid=f"item:{item['plan_id']}", text=mark + parts[-1])
        if selected_after:
            after.selection_set(tuple(row for row in selected_after if after.exists(row)))
        if focused_after and after.exists(focused_after):
            after.focus(focused_after)
        for index, job in enumerate(_STATE["jobs"]):
            history.insert("", "end", iid=f"job:{index}", values=(job["status"],
                           f"{job['output_root']} | {job['journal_path']} | {job['message']}"))
        for entry in _STATE["entries"]:
            history.insert("", "end", values=(entry["status"], f"{entry['file_id']} {entry['message']}"))
        if selected_history and history.exists(selected_history[0]):
            history.selection_set(selected_history[0])
        for text in ("선택 항목 승인", "선택 항목 제외"):
            buttons[text].configure(state="normal" if plan and plan["items"] else "disabled")
        buttons["승인 항목 실행"].configure(state="normal" if plan and
            any(item["approved"] for item in plan["items"]) and not _STATE["execution_error"] else "disabled")
        if _STATE["last_notice"]:
            status_var.set(_STATE["last_notice"])

    def choose_action(action: Action) -> None:
        try:
            _select_execution_action(action)
        finally:
            refresh(keep_after_selection=True)

    action_options = ttk.Frame(after.master)
    action_options.pack(fill="x", before=after, padx=4, pady=4)
    ttk.Label(action_options, text="실행 방식").pack(side="left", padx=(0, 8))
    ttk.Radiobutton(action_options, text="심링크 만들기", value="symlink", variable=action_var,
                    command=lambda: invoke(lambda: choose_action("symlink"))).pack(side="left")
    ttk.Radiobutton(action_options, text="원본 파일 이동", value="move", variable=action_var,
                    command=lambda: invoke(lambda: choose_action("move"))).pack(side="left", padx=(8, 0))

    def on_files_double_click(event: tk.Event[Any]) -> None:
        row = files_view.identify_row(event.y)
        if row.startswith("dir:"):
            invoke(lambda: (toggle_folder_selection(row[4:]), refresh()))
        elif row.startswith("file:"):
            invoke(lambda: (toggle_file_selection(row[5:]), refresh()))

    def on_after_double_click(event: tk.Event[Any]) -> None:
        row = after.identify_row(event.y)
        if row.startswith("item:"):
            invoke(lambda: (toggle_item_approval(row[5:]), refresh(keep_after_selection=True)))

    def set_selected_approval(approved: bool) -> None:
        plan: Plan | None = _STATE["plan"]
        if plan is None:
            return
        selected = {row[5:] for row in after.selection() if row.startswith("item:")}
        if not selected:
            _STATE["last_notice"] = "정리 후 목록에서 파일 행을 선택하세요."
        else:
            for item in plan["items"]:
                if item["plan_id"] in selected:
                    item["approved"] = approved
            action = "승인" if approved else "제외"
            _STATE["last_notice"] = f"선택한 파일 {len(selected)}개를 {action}했습니다."
        refresh(keep_after_selection=True)

    def on_drag_start(event: tk.Event[Any]) -> None:
        nonlocal drag_start
        row = after.identify_row(event.y)
        drag_start = (row, event.x, event.y) if row.startswith("item:") else None

    def on_drag_drop(event: tk.Event[Any]) -> None:
        nonlocal drag_start
        origin, drag_start = drag_start, None
        if origin is None:
            return
        row, start_x, start_y = origin
        if max(abs(event.x - start_x), abs(event.y - start_y)) < 5 or not after.exists(row):
            return
        folder_row = after.identify_row(event.y)
        if folder_row.startswith("item:"):
            folder_row = after.parent(folder_row)
        if folder_row == after.parent(row):
            return
        folder = folder_row[5:] if folder_row.startswith("adir:") else "."
        invoke(lambda: (move_item_to_folder(row[5:], folder), refresh()))

    def choose_history() -> bool:
        selected = history.selection()
        if selected and selected[0].startswith("job:"):
            job = _STATE["jobs"][int(selected[0][4:])]
            if job["status"] not in ("COMMITTED", "ROLLED_BACK"):
                raise ValueError("성공한 커밋 기록이 없는 작업입니다.")
            _STATE["journal_path"] = job["journal_path"]
            return True
        chosen = filedialog.askopenfilename(parent=root, title="조회하거나 되돌릴 실행 기록", filetypes=[("실행 기록", "*.jsonl")])
        if chosen:
            _STATE["journal_path"] = chosen
        return bool(chosen)

    def show_history() -> None:
        if choose_history():
            on_history()
            refresh()

    def undo_history() -> None:
        if choose_history() and messagebox.askyesno("작업 되돌리기", "선택한 기록의 작업을 되돌릴까요?", parent=root):
            on_rollback()
            refresh()

    def reopen_plan() -> None:
        plan_path = filedialog.askopenfilename(parent=root, title="재검토할 저장 계획", filetypes=[("계획", "*.json")])
        if not plan_path:
            return
        log_path = filedialog.asksaveasfilename(parent=root, title="기존 실행 기록 또는 새 기록 경로", defaultextension=".jsonl")
        if log_path:
            resume_interrupted_job(plan_path, log_path)
            refresh()

    ttk.Button(root, text="저장 계획 재검토 / 완료 확인", command=lambda: invoke(reopen_plan)).pack(anchor="e", padx=10)
    root.bind("<<ExecutionResults>>", lambda event: refresh(keep_after_selection=True), add="+")

    files_view.bind("<Double-1>", on_files_double_click)
    after.bind("<Double-1>", on_after_double_click)
    after.bind("<ButtonPress-1>", on_drag_start)
    after.bind("<ButtonRelease-1>", on_drag_drop)
    for text, callback in (
        ("파일 탐색", lambda: (on_scan(source.get()), refresh())),
        ("계획 미리보기", lambda: (on_preview(source.get(), output.get()), refresh())),
        ("선택 항목 승인", lambda: set_selected_approval(True)),
        ("선택 항목 제외", lambda: set_selected_approval(False)),
        ("승인 항목 실행", lambda: (on_execute(new_journal=True), refresh())),
        ("실행 이력", show_history),
        ("선택 이력 되돌리기", undo_history),
    ):
        buttons[text].configure(command=lambda fn=callback: invoke(fn), state="normal")
    refresh()
    if auto_scan and source.get().strip():
        root.after(0, lambda: invoke(lambda: (on_scan(source.get()), refresh())))


def launch(
    *,
    demo: bool = False,
    background: bool = False,
    session: AppSession | None = None,
    source_root: str = "",
    output_root: str = "",
    auto_scan: bool = False,
) -> None:
    """GUI 이벤트를 연결하고 백그라운드 감시 및 세션 옵션을 지원한다."""
    root = tk.Tk()
    if background:
        root.withdraw()
    root.title("JAPA · " + ("MOCK 데모 (실제 작업 없음)" if demo else "파일 정리"))
    root.geometry("1000x800")
    source = tk.StringVar(root, value=source_root)
    output = tk.StringVar(root, value=output_root)

    def preview_folder(variable: tk.StringVar) -> None:
        folder = variable.get()
        if not folder.strip():
            raise ValueError("미리 볼 폴더를 선택해 주세요.")
        show_folder_preview(root, Path(folder).expanduser().absolute())

    def choose_folder(variable: tk.StringVar) -> None:
        selected = filedialog.askdirectory(parent=root)
        if selected:
            variable.set(selected)
            preview_folder(variable)

    def invoke(callback: Callable[[], None]) -> None:
        """UI 경계에서만 미구현/기본 오류를 표시한다."""
        try:
            callback()
        except (NotImplementedError, ValueError, OSError, RuntimeError) as error:
            messagebox.showinfo("처리 안내", str(error), parent=root)

    if not demo:
        automatic = ttk.Frame(root, name="automatic")
        automatic.pack(fill="x", padx=10, pady=10)
        automatic_title = ttk.Label(automatic, text="default 폴더 · 자동 분류할 폴더", font=("", 11, "bold"))
        automatic_title.pack(anchor="w")
        Tooltip(automatic_title, "자동 분류할 Source와 정리할 Target을 저장합니다. 폴더 감시하기를 체크한 상태에서 새 파일이 들어오면 전송 동의 창이 표시됩니다.")
        configured_sources: list[str] = []
        configured_targets: list[str] = []
        summary = tk.StringVar(root, value="감시할 Source 0개 / 정리할 Target 0개")

        def apply_folders(source_roots: list[str], output_roots: list[str]) -> None:
            if ((source_roots != configured_sources or output_roots != configured_targets)
                    and watch_window is not None and watch_window.winfo_exists()):
                watch_window.configuration_changed()
            configured_sources[:] = source_roots
            configured_targets[:] = output_roots
            summary.set(f"감시할 Source {len(source_roots)}개 / 정리할 Target {len(output_roots)}개")

        def restore_folders() -> None:
            config = folder_config.load_folder_lists()
            if config is not None:
                apply_folders(config["source_roots"], config["output_roots"])

        settings_window: FolderSettings | None = None
        watch_window: WatchWindow | None = None

        def open_settings() -> None:
            nonlocal settings_window
            if settings_window is not None and settings_window.winfo_exists():
                settings_window.lift()
                return
            settings_window = FolderSettings(root, configured_sources, configured_targets, apply_folders)

        watching = tk.BooleanVar(root, value=False)
        watch_status = tk.StringVar(root, value="감시 꺼짐")

        def sync_watch(phase: str, message: str) -> None:
            watching.set(phase in ("starting", "running"))
            watch_toggle.configure(state="disabled" if phase == "stopping" else "normal")
            watch_status.set(message)

        def ensure_watch() -> WatchWindow:
            nonlocal watch_window
            if watch_window is None or not watch_window.winfo_exists():
                watch_window = WatchWindow(root, lambda: (configured_sources[:], configured_targets[:]),
                                           on_state=sync_watch, on_results=receive_results)
                watch_window.auto_review.set(True)
                watch_window.protocol("WM_DELETE_WINDOW", watch_window.withdraw)
                watch_window.withdraw()
            return watch_window

        def receive_results(results: list[ExecutionResult]) -> None:
            record_execution_results(results)
            root.event_generate("<<ExecutionResults>>", when="tail")

        def toggle_watch() -> None:
            watch = ensure_watch()
            if watching.get():
                watch.start()
            else:
                watch.stop()

        def open_watch() -> None:
            watch = ensure_watch()
            watch.deiconify()
            watch.lift()

        controls = ttk.Frame(automatic)
        controls.pack(fill="x", pady=5)
        settings_button = ttk.Button(controls, text="default 폴더 설정", command=open_settings)
        settings_button.pack(side="left")
        Tooltip(settings_button, "자동 감시할 Source와 정리할 Target을 선택하고 저장합니다. 수동 선택과 별개입니다.")
        watch_toggle = ttk.Checkbutton(controls, text="폴더 감시하기", variable=watching, command=toggle_watch)
        watch_toggle.pack(side="left", padx=12)
        Tooltip(watch_toggle, "체크하면 저장된 Source와 그 하위 폴더의 새 파일을 감시하고, 해제하면 중지합니다. 서버 전송과 파일 실행에는 별도 동의가 필요합니다.")
        detected_button = ttk.Button(controls, text="감지 파일 보기", command=open_watch)
        detected_button.pack(side="left")
        Tooltip(detected_button, "새 파일이 들어왔을 때 뜬 검토 창을 닫았다면, 여기에서 다시 열 수 있습니다. 목록에서 파일을 선택하고 ‘선택 파일 다시 검토’를 누르세요. 다시 검토하기는 감시 중에만 가능하며, 감시를 재시작하면 목록이 초기화됩니다.")
        ttk.Label(automatic, textvariable=summary).pack(anchor="w")
        ttk.Label(automatic, textvariable=watch_status, wraplength=950).pack(anchor="w", pady=3)
        background_ui = BackgroundUI(root, session, lambda: watch_window, controls_parent=automatic)

        def initialize() -> None:
            try:
                restore_folders()
                if background:
                    if not configured_sources or not configured_targets:
                        raise ValueError("기본 Source와 Target을 먼저 저장하세요.")
                    ensure_watch().start()
            except (ValueError, OSError, RuntimeError) as error:
                background_ui.show()
                if background:
                    messagebox.showerror("감시 설정 확인", str(error), parent=root)
                else:
                    messagebox.showinfo("처리 안내", str(error), parent=root)

        root.after_idle(initialize)

    ttk.Separator(root, orient="horizontal").pack(fill="x", padx=10, pady=8)
    manual = ttk.Frame(root, name="manual")
    manual.pack(fill="both", expand=True, padx=10)
    manual_title = ttk.Label(manual, text="manual · 분류할 폴더 수동 선택", font=("", 11, "bold"))
    manual_title.pack(anchor="w")
    if not demo:
        Tooltip(manual_title, "이번에 직접 분류할 폴더를 선택합니다. default 설정과 별개이며 자동 감시하지 않습니다.")
    for label, variable in (("분류할 폴더 (Source)", source), ("정리할 위치 (Target)", output)):
        row = ttk.Frame(manual)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text=label, width=24).pack(side="left")
        ttk.Entry(row, textvariable=variable, state="readonly" if demo else "normal").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            row,
            text="폴더 선택",
            state="disabled" if demo else "normal",
            command=lambda v=variable: invoke(lambda: choose_folder(v)),
        ).pack(side="left")

        if not demo:
            ttk.Button(
                row,
                text="폴더 미리보기",
                command=lambda v=variable: invoke(lambda: preview_folder(v)),
            ).pack(side="left")

    toolbar = ttk.Frame(manual)
    toolbar.pack(fill="x", padx=10)
    buttons = {}
    for text, callback in (
        ("파일 탐색", lambda: on_scan(source.get())),
        ("계획 미리보기", lambda: on_preview(source.get(), output.get())),
        ("승인 항목 실행", on_execute),
        ("실행 이력", on_history),
        ("선택 이력 되돌리기", on_rollback),
    ):
        buttons[text] = ttk.Button(toolbar, text=text, command=lambda fn=callback: invoke(fn),
                                   state="normal" if demo else "disabled")
        buttons[text].pack(side="left")
        Tooltip(
            buttons[text],
            "MOCK 데모: 실제 파일을 변경하지 않습니다."
            if demo
            else "파일 탐색 → 계획 미리보기 → 항목 승인 → 실행 순서로 진행합니다.",
        )

    if demo:
        Tooltip(
            manual_title,
            "MOCK: 파일 행 더블클릭 → 미리보기 → 오른쪽 행 더블클릭 승인 → 실행 (파일 변경 없음)",
        )

    status_var = tk.StringVar(
        master=root,
        value=(
            "MOCK: 파일 행 더블클릭 → 미리보기 → 오른쪽 행 더블클릭 승인 → 실행 (파일 변경 없음)"
            if demo
            else "폴더 선택 → 파일 탐색 → 계획 미리보기 → 승인/드래그앤드랍 수정 → 실행"
        ),
    )
    ttk.Label(manual, textvariable=status_var).pack(pady=8)
    files = ttk.Treeview(manual, columns=("selected", "file"), show="headings", height=5)
    files.heading("selected", text="선택")
    files.heading("file", text="탐색된 파일")
    files.pack(fill="x", padx=10)
    comparison = ttk.Frame(manual)
    comparison.pack(fill="both", expand=True, padx=10, pady=8)
    comparison_trees = []
    for title in ("정리 전", "정리 후"):
        panel = ttk.LabelFrame(comparison, text=title)
        panel.pack(side="left", fill="both", expand=True)
        tree = ttk.Treeview(panel)
        tree.pack(fill="both", expand=True)
        comparison_trees.append(tree)
        if title == "정리 후" and not demo:
            review_controls = ttk.Frame(panel)
            review_controls.pack(fill="x")
            for text in ("선택 항목 승인", "선택 항목 제외"):
                buttons[text] = ttk.Button(review_controls, text=text)
                buttons[text].pack(side="left", padx=4, pady=4)
                Tooltip(buttons[text], "Ctrl 또는 Shift를 누른 채 클릭하면 여러 파일 행을 선택할 수 있습니다.")
    history = ttk.Treeview(manual, columns=("status", "message"), show="headings", height=4)
    history.heading("status", text="실행 상태")
    history.heading("message", text="기록 / 충돌 안내")
    history.pack(fill="x", padx=10, pady=8)
    if not demo:
        ttk.Button(root, text="이력 리플레이", command=lambda: invoke(lambda: on_replay(root))).pack(
            anchor="e", padx=10, pady=(0, 8)
        )
    if demo:
        from demo import connect_gui

        connect_gui(source, output, files, *comparison_trees, history, buttons)
    else:
        _connect_live_gui(
            root, source, output, files, *comparison_trees, history, buttons, status_var, invoke, auto_scan=auto_scan
        )
    root.mainloop()
