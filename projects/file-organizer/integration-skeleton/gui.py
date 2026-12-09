"""Role D: tkinter 기본 화면과 이벤트 자리. 처리 로직은 공통 핵심 모듈에 둔다."""

from __future__ import annotations

import copy
import os
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

import classifier
import executor
import folder_config
import journal
import llm_settings
import planner
import safety
import scanner
import workflow
from app_session import AppSession
from background_ui import BackgroundUI
from folder_preview import show_folder_preview
from folder_settings import FolderSettings
from manual_preview import ManualPreviewWindow, ManualSelection
from manual_batch import ManualBatchWindow
from models import Action, ExecutionResult, JournalEntry, LLMRequest, Plan
from replay import read_replay_entries, replay_steps, show_replay
from ui_scroll import ScrollPage, ScrolledTree
from ui_tooltip import Tooltip
from watch_panel import WatchWindow


def _default_state() -> dict[str, Any]:
    """GUI 상태 초기값을 생성한다."""
    return {
        "files": [],
        "scanned_source": "",
        "plan": None,
        "revision": 0,
        "plan_journal": "",
        "entries": [],
        "jobs": [],
        "execution_error": "",
        "max_depth": None,
        "exclude_dirs": (),
        "modified_from": None,
        "modified_to": None,
        "extensions": (),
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


def _discard_plan() -> None:
    _STATE["revision"] += 1
    _STATE["plan"] = None
    _STATE["plan_journal"] = ""
    _STATE["execution_error"] = ""


def on_scan(source_root: str) -> None:
    """절대 원본 경로 -> 파일 체크 목록 갱신 및 기존 계획 폐기."""
    _discard_plan()
    _STATE["files"] = []
    _STATE["scanned_source"] = ""
    if not source_root.strip():
        raise ValueError("원본 폴더 경로를 입력하세요.")
    resolved = str(Path(source_root).resolve())
    filters = {key: _STATE[key] for key in ("modified_from", "modified_to", "extensions") if _STATE[key]}
    scanned = scanner.scan_files(resolved, max_depth=_STATE["max_depth"], exclude_dirs=_STATE["exclude_dirs"], **filters)
    _STATE["files"] = [copy.deepcopy(file) for file in scanned]
    _STATE["scanned_source"] = resolved
    _STATE["last_notice"] = f"파일 {len(scanned)}개를 찾았습니다. 정리할 파일을 선택하세요."


def toggle_file_selection(file_id: str) -> bool:
    """파일 선택 상태를 반전하고 기존 계획과 승인을 즉시 폐기한다."""
    for file in _STATE["files"]:
        if file["file_id"] == file_id:
            file["selected"] = not file["selected"]
            _discard_plan()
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
    _discard_plan()
    return next_state


def select_all_files(selected: bool) -> int:
    """모든 파일의 선택 상태를 일괄 변경하고 기존 계획을 폐기한다."""
    for file in _STATE["files"]:
        file["selected"] = selected
    _discard_plan()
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
    _discard_plan()
    return count


def _manual_selection(source_root: str, output_root: str) -> ManualSelection:
    if not source_root.strip() or not output_root.strip():
        raise ValueError("원본 폴더와 결과 폴더 경로를 모두 입력하세요.")
    src = Path(source_root).resolve()
    if _STATE["scanned_source"] and src != Path(_STATE["scanned_source"]):
        raise ValueError("원본 폴더가 변경되었습니다. 파일을 다시 탐색하세요.")
    if not any(file["selected"] for file in _STATE["files"]):
        raise ValueError("정리할 파일을 하나 이상 선택하세요.")
    return ManualSelection(str(src), str(Path(output_root).resolve()), copy.deepcopy(_STATE["files"]),
                           _STATE["action"], _STATE["allow_excerpts"],
                           copy.deepcopy(_STATE["allowed_excerpt_ids"]), _STATE["max_chars"])


def _accept_preview(plan: Plan) -> None:
    _STATE["plan"] = plan
    _STATE["execution_error"] = execution_error(plan)
    pending = len(plan["files"]) - len(plan["items"])
    _STATE["last_notice"] = f"분류 제안 {len(plan['items'])}개 · 보류 {pending}개"
    if _STATE["execution_error"]:
        _STATE["last_notice"] += " · 실행 불가: " + _STATE["execution_error"]
    elif plan["items"]:
        _STATE["last_notice"] += " · 실행할 항목을 승인하세요."


def on_preview(source_root: str, output_root: str) -> None:
    """동기 호출자용 미리보기. Tk 창은 같은 작업을 백그라운드에서 진행한다."""
    _discard_plan()
    selection = _manual_selection(source_root, output_root)
    request = selection.prepare()
    confirm = _STATE["llm_confirm_callback"]
    if confirm is not None and confirm(request):
        _accept_preview(selection.classify(request, _STATE["endpoint"], _STATE["model"]))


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
    _STATE["revision"] += 1


def _sync_moved_files(entries: list[JournalEntry]) -> str:
    """커밋·원복이 현재 탐색한 폴더에 미친 변화만 반영한다."""
    if not _STATE["scanned_source"]:
        return ""
    root = Path(_STATE["scanned_source"])
    removed: set[Path] = set()
    added = False
    for entry in entries:
        if entry["action"] != "move" or entry["status"] not in ("COMMITTED", "ROLLED_BACK"):
            continue
        old, new = Path(entry["src_abs_path"]), Path(entry["dst_abs_path"])
        if entry["status"] == "ROLLED_BACK":
            old, new = new, old
        removed.add(old)
        if new.is_relative_to(root):
            added = True
    files = _STATE["files"]
    if added:
        selected = {file["rel_path"] for file in files if file["selected"]}
        try:
            on_scan(str(root))
        except (ValueError, OSError) as error:
            return f"원본 목록을 다시 탐색하세요 ({error})."
        for file in _STATE["files"]:
            file["selected"] = file["rel_path"] in selected
        return "파일 이동 결과를 반영해 원본 목록을 갱신했습니다."
    remaining = [file for file in files if root / file["rel_path"] not in removed]
    if len(remaining) != len(files):
        _discard_plan()
        _STATE["files"] = remaining
        return "이동한 파일을 원본 목록에서 제외했습니다."
    return ""


def record_execution_results(results: list[ExecutionResult]) -> None:
    """자동 검토 창이 닫혀도 이번 세션의 Target별 기록 경로를 유지한다."""
    jobs = {Path(job["journal_path"]): job for job in _STATE["jobs"]}
    changed_entries = []
    for result in results:
        path = Path(result["journal_path"])
        previous = jobs.get(path)
        if previous is not None and previous["status"] == "ROLLED_BACK":
            continue
        if previous is None or previous["status"] != result["status"]:
            changed_entries.extend(e for e in result["entries"] if e["status"] == result["status"])
        jobs[path] = copy.deepcopy(result)
    _STATE["jobs"] = list(jobs.values())
    if changed_entries:
        notice = _sync_moved_files(changed_entries)
        if notice:
            _STATE["last_notice"] = notice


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
    return _open_plan_for_review(loaded)


def _open_plan_for_review(loaded: Plan, journal_path: str = "") -> Plan:
    prepared = workflow.prepare_review(loaded)
    error = execution_error(prepared)
    _discard_plan()
    _STATE["plan"] = prepared
    _STATE["files"] = copy.deepcopy(prepared["files"])
    _STATE["scanned_source"] = prepared["source_root"]
    _STATE["execution_error"] = error
    _STATE["plan_journal"] = journal_path
    if prepared["items"]:
        _STATE["action"] = prepared["items"][0]["action"]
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

    if _STATE["plan"] is not plan:
        raise ValueError("확인 중 계획이 변경되었습니다. 다시 검토하세요.")
    if _STATE["plan_journal"]:
        journal_path = _STATE["plan_journal"]
    elif new_journal:
        journal_path = executor.default_journal_path(plan["output_root"])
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
    _discard_plan()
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
    if not os.path.lexists(resolved_journal):
        prepared = _open_plan_for_review(loaded, resolved_journal)
        _STATE["journal_path"] = resolved_journal
        _STATE["last_notice"] = "커밋 기록이 없습니다. 계획을 다시 검토하고 항목을 승인한 뒤 실행하세요."
        if prepared["items"] != loaded["items"]:
            _STATE["last_notice"] += " 목적지가 변경되었습니다. 완료 확인에 사용할 최종 계획을 새로 저장하세요."
        return []
    # 불러온 계획은 미승인이다. 기존 기록과 비교만 하며 파일을 다시 이동하지 않는다.
    executor.resume_job(loaded, resolved_journal)
    entries = journal.read_entries(resolved_journal)
    _discard_plan()
    _STATE["journal_path"] = resolved_journal
    _STATE["entries"] = entries
    _STATE["last_notice"] = f"이미 완료된 작업 {len(entries)}건을 확인했습니다. 중복 실행하지 않습니다."
    return entries


def on_rollback() -> None:
    """선택된 실행 이력 -> 보수적 원복 및 충돌 안내."""
    journal_path = _require_journal_path()
    entries = executor.rollback_job(journal_path)
    _STATE["entries"] = entries
    if any(entry["status"] == "CONFLICT" for entry in entries):
        _STATE["last_notice"] = "원복 중 외부 변경(CONFLICT) 항목이 발견되어 보존했습니다."
    else:
        for job in _STATE["jobs"]:
            if Path(job["journal_path"]) == Path(journal_path) and job["status"] == "COMMITTED":
                job.update(status="ROLLED_BACK", entries=job["entries"] + entries, message="")
        list_notice = _sync_moved_files(entries)
        notice = f"되돌리기 완료: {len(entries)}건" if entries else "이미 되돌린 작업입니다."
        _STATE["last_notice"] = f"{notice} · {list_notice}" if list_notice else notice


class _ScanOptions(simpledialog.Dialog):
    """수동 탐색에 사용할 날짜·확장자·폴더 범위를 편집한다."""

    def body(self, parent):
        self.fields = {}
        for row, (key, label) in enumerate((
            ("modified_from", "수정일 시작 (포함)"),
            ("modified_to", "수정일 종료 (포함)"),
            ("extensions", "확장자 (쉼표 구분)"),
            ("max_depth", "최대 깊이 (루트 파일은 0)"),
            ("exclude_dirs", "제외 폴더 (상대 경로, 쉼표 구분)"),
        )):
            value = _STATE.get(key)
            if key in ("modified_from", "modified_to") and value is not None:
                value = value.isoformat().replace("+00:00", "Z")
            elif key in ("extensions", "exclude_dirs"):
                value = ", ".join(value or ())
            field = ttk.Entry(parent, width=36)
            if value is not None:
                field.insert(0, str(value))
            self.fields[key] = field
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=4, pady=3)
            field.grid(row=row, column=1, sticky="ew", padx=4, pady=3)
        ttk.Label(parent, text="빈 값은 제한 없이 탐색합니다. 수정일은 현지 날짜 YYYY-MM-DD 또는\n"
                              "UTC 시각 YYYY-MM-DDTHH:MM:SSZ로 입력하세요.").grid(
            row=len(self.fields), columnspan=2, sticky="w", padx=4, pady=5)
        return self.fields["modified_from"]

    def validate(self):
        values = {key: entry.get().strip() for key, entry in self.fields.items()}
        try:
            depth = int(values["max_depth"]) if values["max_depth"] else None
            if depth is not None and depth < 0:
                raise ValueError("최대 깊이는 0 이상의 정수로 입력하세요.")
            self.result = {"max_depth": depth}
            for key in ("modified_from", "modified_to"):
                self.result[key] = scanner.parse_scan_boundary(values[key]) if values[key] else None
            for key in ("extensions", "exclude_dirs"):
                self.result[key] = tuple(part.strip() for part in values[key].split(",") if part.strip())
        except ValueError as error:
            self.result = None
            messagebox.showinfo("탐색 조건", str(error), parent=self)
            return False
        return True

    def buttonbox(self):
        controls = ttk.Frame(self)
        controls.pack(pady=6)
        ttk.Button(controls, text="적용", command=self.ok).pack(side="left", padx=4)
        ttk.Button(controls, text="취소", command=self.cancel).pack(side="left", padx=4)
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)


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
    action_options: ttk.Frame,
    auto_scan: bool = False,
    get_connection: Callable[[], tuple[str, str]] | None = None,
) -> None:
    """실제 GUI 위젯에 상태 갱신, 폴더 트리 선택, 드래그앤드랍 이벤트를 연결한다."""
    configure_options(
        confirm_callback=lambda msg: messagebox.askyesno("확인", msg, parent=root),
        endpoint=os.environ.get("JAPA_LLM_ENDPOINT", classifier.DEFAULT_LLM_ENDPOINT),
        model=os.environ.get("JAPA_LLM_MODEL", classifier.DEFAULT_LLM_MODEL),
    )
    preview_window: ManualPreviewWindow | None = None
    syncing_roots = False
    drag_start: tuple[str, int, int] | None = None
    action_var = tk.StringVar(root, value=_current_action())

    def clear(tree: ttk.Treeview) -> None:
        for row in tree.get_children():
            tree.delete(row)

    def refresh(*, keep_after_selection: bool = False) -> None:
        if preview_window is not None and preview_window.winfo_exists() and not preview_window.is_current():
            preview_window.destroy()
        action_var.set(_current_action())
        selected_history = history.selection()
        selected_after = after.selection() if keep_after_selection else ()
        focused_after = after.focus() if keep_after_selection else ""
        trees = (files_view, before, after, history)
        scroll_positions = [tree.yview()[0] for tree in trees]
        for tree in trees:
            clear(tree)
        folder_selections: dict[str, set[bool]] = {}
        for file in _STATE["files"]:
            for parent in Path(file["rel_path"]).parents:
                folder_selections.setdefault(parent.as_posix(), set()).add(file["selected"])
        dir_nodes: dict[str, str] = {"": ""}
        for file in _STATE["files"]:
            parts = file["rel_path"].split("/")
            parent_iid = ""
            for depth in range(1, len(parts)):
                folder_rel = "/".join(parts[:depth])
                if folder_rel not in dir_nodes:
                    selections = folder_selections[folder_rel]
                    mark = "☑" if selections == {True} else "☐" if selections == {False} else "◐"
                    dir_nodes[folder_rel] = files_view.insert(
                        parent_iid, "end", iid=f"dir:{folder_rel}", text=parts[depth - 1], values=(mark,), open=True
                    )
                parent_iid = dir_nodes[folder_rel]
            files_view.insert(
                parent_iid, "end", iid=f"file:{file['file_id']}", text=parts[-1], values=("☑" if file["selected"] else "☐",)
            )
        plan: Plan | None = _STATE["plan"]
        if plan is not None:
            files_map = {f["file_id"]: f["rel_path"] for f in plan["files"]}
            assigned_ids = {item["file_id"] for item in plan["items"]}
            for fid, relative in files_map.items():
                before.insert("", "end", iid=f"source:{fid}", text=relative,
                              values=("제안 있음" if fid in assigned_ids else "분류 보류",))
            after_dirs: dict[str, str] = {"": ""}
            for item in plan["items"]:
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
                after.insert(parent_iid, "end", iid=f"item:{item['plan_id']}", text=mark + parts[-1],
                             values=(files_map[item["file_id"]], item["reason"]))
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
        for tree, position in zip(trees, scroll_positions):
            if position:
                tree.yview_moveto(position)
        for text in ("선택 항목 승인", "선택 항목 제외", "선택 목적지 수정"):
            buttons[text].configure(state="normal" if plan and plan["items"] else "disabled")
        buttons["계획 저장"].configure(state="normal" if plan else "disabled")
        for text in ("전체 선택", "전체 해제"):
            buttons[text].configure(state="normal" if _STATE["files"] else "disabled")
        buttons["승인 항목 실행"].configure(state="normal" if plan and
            any(item["approved"] for item in plan["items"]) and not _STATE["execution_error"] else "disabled")
        if _STATE["last_notice"]:
            status_var.set(_STATE["last_notice"])

    def choose_action(action: Action) -> None:
        try:
            _select_execution_action(action)
        finally:
            refresh(keep_after_selection=True)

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
            root.event_generate("<<ExecutionResults>>", when="tail")
            refresh()

    def reopen_plan() -> None:
        nonlocal syncing_roots
        plan_path = filedialog.askopenfilename(parent=root, title="재검토할 저장 계획", filetypes=[("계획", "*.json")])
        if not plan_path:
            return
        log_path = filedialog.asksaveasfilename(parent=root, title="기존 실행 기록 또는 새 기록 경로",
                                                defaultextension=".jsonl", confirmoverwrite=False)
        if log_path:
            resume_interrupted_job(plan_path, log_path)
            plan = _STATE["plan"]
            if plan is not None:
                syncing_roots = True
                try:
                    source.set(plan["source_root"])
                    output.set(plan["output_root"])
                finally:
                    syncing_roots = False
            refresh()

    def roots_changed(*, source_changed: bool) -> None:
        if syncing_roots:
            return
        _discard_plan()
        if source_changed:
            _STATE["files"] = []
            _STATE["scanned_source"] = ""
            _STATE["last_notice"] = "원본 폴더가 변경되었습니다. 파일을 다시 탐색하세요."
        else:
            _STATE["last_notice"] = "Target이 변경되었습니다. 계획을 다시 미리보세요."
        refresh()

    def scan() -> None:
        try:
            on_scan(source.get())
        finally:
            refresh()

    def start_preview() -> None:
        nonlocal preview_window
        if preview_window is not None and preview_window.winfo_exists():
            if preview_window.is_current():
                preview_window.lift()
                return
            preview_window.destroy()
        selection = _manual_selection(source.get(), output.get())
        _discard_plan()
        revision = _STATE["revision"]
        _STATE["last_notice"] = "전송 확인 창에서 서버 주소와 전송 내용을 확인하세요."
        refresh()

        def accept(plan: Plan) -> None:
            _accept_preview(plan)
            refresh()

        preview_window = ManualPreviewWindow(
            root, selection, *(get_connection() if get_connection else (_STATE["endpoint"], _STATE["model"])),
            is_current=lambda: _STATE["revision"] == revision,
            on_settings=lambda endpoint, model: _STATE.update(endpoint=endpoint, model=model),
            on_plan=accept,
        )

    source.trace_add("write", lambda *_: roots_changed(source_changed=True))
    output.trace_add("write", lambda *_: roots_changed(source_changed=False))

    def edit_destination() -> None:
        plan = _STATE["plan"]
        selected = [row[5:] for row in after.selection() if row.startswith("item:")]
        if not plan or len(selected) != 1:
            raise ValueError("정리 후 목록에서 목적지를 바꿀 파일 한 개를 선택하세요.")
        item = next(item for item in plan["items"] if item["plan_id"] == selected[0])
        relative = simpledialog.askstring("선택 목적지 수정", "Target 기준 상대 경로와 파일 이름",
                                          initialvalue=item["target_rel_path"], parent=root)
        if relative is not None and relative != item["target_rel_path"]:
            edit_item_target(item["plan_id"], relative)
            _STATE["last_notice"] = "목적지를 변경했습니다. 변경된 경로를 확인하고 다시 승인하세요."
            refresh(keep_after_selection=True)

    def save_plan() -> None:
        path = filedialog.asksaveasfilename(parent=root, title="새 계획 파일 저장", defaultextension=".json",
                                            filetypes=[("계획", "*.json")])
        if path:
            save_current_plan(path)
            _STATE["last_notice"] = f"계획 저장 완료 · {path}"
            refresh(keep_after_selection=True)

    def change_filters() -> None:
        settings = _ScanOptions(root, title="탐색 조건").result
        if settings is not None and any(_STATE.get(key) != value for key, value in settings.items()):
            _STATE.update(settings)
            _STATE["files"] = []
            _STATE["scanned_source"] = ""
            _discard_plan()
            _STATE["last_notice"] = "탐색 조건을 변경했습니다. 파일 탐색을 눌러 다시 선택하세요."
            refresh()

    def set_all_files(selected: bool) -> None:
        count = select_all_files(selected)
        _STATE["last_notice"] = f"탐색된 파일 {len(_STATE['files'])}개 중 {count}개를 선택했습니다."
        refresh()

    def show_selected_source(event: tk.Event) -> None:
        plan = _STATE["plan"]
        if plan:
            selected = set(after.selection())
            rows = [f"source:{item['file_id']}" for item in plan["items"] if f"item:{item['plan_id']}" in selected]
            before.selection_set(rows)
            if rows:
                before.see(rows[0])

    after.bind("<<TreeviewSelect>>", show_selected_source)
    for text, callback in (
        ("전체 선택", lambda: set_all_files(True)), ("전체 해제", lambda: set_all_files(False)),
        ("탐색 조건", change_filters), ("선택 목적지 수정", edit_destination),
        ("계획 저장", save_plan), ("저장 계획 재검토 / 완료 확인", reopen_plan),
    ):
        buttons[text].configure(command=lambda fn=callback: invoke(fn))
    root.bind("<<ExecutionResults>>", lambda event: refresh(keep_after_selection=True), add="+")

    files_view.bind("<Double-1>", on_files_double_click)
    after.bind("<Double-1>", on_after_double_click)
    after.bind("<ButtonPress-1>", on_drag_start)
    after.bind("<ButtonRelease-1>", on_drag_drop)
    for text, callback in (
        ("파일 탐색", scan),
        ("계획 미리보기", start_preview),
        ("선택 항목 승인", lambda: set_selected_approval(True)),
        ("선택 항목 제외", lambda: set_selected_approval(False)),
        ("승인 항목 실행", lambda: (on_execute(new_journal=True), refresh())),
        ("실행 이력", show_history),
        ("선택 이력 되돌리기", undo_history),
    ):
        buttons[text].configure(command=lambda fn=callback: invoke(fn), state="normal")
    refresh()
    if auto_scan and source.get().strip():
        root.after(0, lambda: invoke(scan))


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
    page = ScrollPage(root, name="page")
    page.pack(fill="both", expand=True)
    source = tk.StringVar(root, value=source_root)
    output = tk.StringVar(root, value=output_root)
    batch_window: ManualBatchWindow | None = None
    connection = {"endpoint": "", "model": ""}

    def get_connection() -> tuple[str, str]:
        return connection["endpoint"], connection["model"]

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
        automatic = ttk.Frame(page.content, name="automatic")
        llm_panel = ttk.LabelFrame(page.content, text="LLM 연결 · default / manual 공통", name="llm")
        llm_panel.pack(fill="x", padx=10, pady=(10, 0))
        connection_summary = tk.StringVar(root, value="LLM 연결 설정이 필요합니다.")
        connection_window = None

        def apply_connection(config: dict[str, str]) -> None:
            connection.update(config)
            connection_summary.set(f"서버: {config['endpoint']}\n모델: {config['model']}")

        def open_connection() -> None:
            nonlocal connection_window
            if connection_window is not None and connection_window.winfo_exists():
                connection_window.lift()
                return
            connection_window = llm_settings.ConnectionSettings(root, connection, apply_connection)

        ttk.Button(llm_panel, text="LLM 연결 설정", command=open_connection).pack(side="right", padx=8, pady=6)
        ttk.Label(llm_panel, textvariable=connection_summary, wraplength=770).pack(side="left", padx=8, pady=6)
        try:
            apply_connection(llm_settings.load())
        except (OSError, ValueError) as error:
            connection_summary.set(f"LLM 설정 확인 필요: {error}")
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
                                           on_state=sync_watch, on_results=receive_results, get_connection=get_connection)
                watch_window.auto_review.set(True)
                watch_window.protocol("WM_DELETE_WINDOW", watch_window.withdraw)
                watch_window.withdraw()
            return watch_window

        def receive_results(results: list[ExecutionResult]) -> None:
            record_execution_results(results)
            root.event_generate("<<ExecutionResults>>", when="tail")

        def sync_review_history(_event: tk.Event) -> None:
            if batch_window is not None and batch_window.winfo_exists() and batch_window.review_open():
                batch_window.review_window.sync_results(_STATE["jobs"])
            if watch_window is not None and watch_window.winfo_exists():
                review_window = watch_window.review_window
                if review_window is not None and review_window.winfo_exists():
                    review_window.sync_results(_STATE["jobs"])

        root.bind("<<ExecutionResults>>", sync_review_history, add="+")

        def start_background_watch() -> None:
            if not configured_sources or not configured_targets:
                raise ValueError("기본 Source와 Target을 먼저 저장하세요.")
            ensure_watch().start()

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
        background_ui = BackgroundUI(root, session, lambda: watch_window, controls_parent=automatic,
                                     start_background=start_background_watch,
                                     manual_busy=lambda: bool(batch_window is not None and batch_window.winfo_exists()
                                         and batch_window.review_open() and batch_window.review_window.busy))

        def initialize() -> None:
            try:
                restore_folders()
                if background:
                    start_background_watch()
            except (ValueError, OSError, RuntimeError) as error:
                background_ui.show()
                if background:
                    messagebox.showerror("감시 설정 확인", str(error), parent=root)
                else:
                    messagebox.showinfo("처리 안내", str(error), parent=root)

        root.after_idle(initialize)

    ttk.Separator(page.content, orient="horizontal").pack(fill="x", padx=10, pady=3)
    manual = ttk.Frame(page.content, name="manual")
    manual.pack(fill="both", expand=True, padx=10)
    manual_title = ttk.Label(manual, text="manual · 분류할 폴더 수동 선택", font=("", 11, "bold"))
    manual_title.pack(anchor="w")
    if not demo:
        Tooltip(manual_title, "이번에 직접 분류할 폴더를 선택합니다. default 설정과 별개이며 자동 감시하지 않습니다.")
        def open_manual_batch() -> None:
            nonlocal batch_window
            if batch_window is not None and batch_window.winfo_exists():
                batch_window.lift()
                return
            options = {key: _STATE[key] for key in
                       ("max_depth", "exclude_dirs", "modified_from", "modified_to", "extensions")}
            batch_window = ManualBatchWindow(
                root, [source.get()] if source.get().strip() else [],
                [output.get()] if output.get().strip() else [], options=options,
                on_results=receive_results, endpoint=_STATE["endpoint"], model=_STATE["model"],
                get_connection=get_connection,
            )

        ttk.Button(manual, text="여러 폴더 정리 (Source / Target)", command=open_manual_batch).pack(anchor="w")
    for label, variable in (("분류할 폴더 (Source)", source), ("정리할 위치 (Target)", output)):
        row = ttk.Frame(manual)
        row.pack(fill="x", pady=2)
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
    actions = (("파일 탐색", "계획 미리보기", "승인 항목 실행", "실행 이력", "선택 이력 되돌리기") if demo
               else ("탐색 조건", "파일 탐색", "전체 선택", "전체 해제", "계획 미리보기", "계획 저장", "승인 항목 실행"))
    for text in actions:
        buttons[text] = ttk.Button(toolbar, text=text)
        buttons[text].pack(side="left", padx=(0, 3))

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
    ttk.Label(manual, textvariable=status_var, wraplength=960).pack(pady=3)
    file_list = ScrolledTree(manual, columns=("selected", "file") if demo else ("selected",),
                             show="headings" if demo else "tree headings", height=4)
    files = file_list.tree
    if demo:
        files.heading("selected", text="선택")
        files.heading("file", text="탐색된 파일")
    else:
        files.heading("#0", text="탐색된 폴더 / 파일")
        files.heading("selected", text="선택 (행 더블클릭)")
        files.column("selected", width=155, stretch=False, anchor="center")
    file_list.pack(fill="x", padx=10)
    comparison = ttk.Frame(manual)
    comparison.pack(fill="both", expand=True, padx=10, pady=3)
    comparison_trees = []
    for title in ("정리 전", "정리 후"):
        panel = ttk.LabelFrame(comparison, text=title)
        panel.pack(side="left", fill="both", expand=True)
        columns = ()
        if not demo:
            columns = ("state",) if title == "정리 전" else ("source", "reason")
        table = ScrolledTree(panel, columns=columns, height=5)
        tree = table.tree
        if not demo and title == "정리 전":
            tree.heading("#0", text="원본 경로")
            tree.column("#0", width=140)
            tree.heading("state", text="분류 상태")
            tree.column("state", width=75, stretch=False)
        elif not demo:
            for key, label, width in (("#0", "목적지", 160), ("source", "원본 경로", 140), ("reason", "분류 이유", 155)):
                tree.heading(key, text=label)
                tree.column(key, width=width)
        table.pack(fill="both", expand=True)
        comparison_trees.append(tree)
        if title == "정리 후" and not demo:
            action_options = ttk.Frame(panel)
            action_options.pack(fill="x", before=table, padx=4, pady=4)
            review_controls = ttk.Frame(panel)
            review_controls.pack(side="bottom", fill="x", before=table)
            for text in ("선택 항목 승인", "선택 항목 제외", "선택 목적지 수정"):
                buttons[text] = ttk.Button(review_controls, text=text)
                buttons[text].pack(side="left", padx=4, pady=4)
                if text != "선택 목적지 수정":
                    Tooltip(buttons[text], "Ctrl 또는 Shift를 누른 채 클릭하면 여러 파일 행을 선택할 수 있습니다.")
    history_list = ScrolledTree(manual, columns=("status", "message"), show="headings", height=3)
    history = history_list.tree
    history.heading("status", text="실행 상태")
    history.heading("message", text="기록 / 충돌 안내")
    if not demo:
        footer = ttk.Frame(manual)
        footer.pack(side="bottom", before=comparison, fill="x", padx=10, pady=(0, 3))
        for text in ("실행 이력", "선택 이력 되돌리기"):
            buttons[text] = ttk.Button(footer, text=text)
            buttons[text].pack(side="left", padx=(0, 3))
        buttons["저장 계획 재검토 / 완료 확인"] = ttk.Button(footer, text="저장 계획 재검토 / 완료 확인")
        buttons["저장 계획 재검토 / 완료 확인"].pack(side="right")
        ttk.Button(footer, text="이력 리플레이", command=lambda: invoke(lambda: on_replay(root))).pack(side="right", padx=4)
    history_list.pack(side="bottom", before=comparison, fill="x", padx=10, pady=3)
    if demo:
        from demo import connect_gui

        connect_gui(source, output, files, *comparison_trees, history, buttons)
    else:
        _connect_live_gui(
            root, source, output, files, *comparison_trees, history, buttons, status_var, invoke,
            action_options=action_options, auto_scan=auto_scan,
            get_connection=get_connection,
        )
    page.bind_wheel()
    root.mainloop()
