"""Role D: tkinter 기본 화면과 이벤트 자리. 처리 로직은 공통 핵심 모듈에 둔다."""

import copy
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import content
import executor
import planner
import safety
import scanner
import workflow
from models import Action, Excerpt, LLMRequest, Method, Plan, Rule, ScannedFile


def _default_state() -> dict[str, Any]:
    """GUI 상태 초기값을 생성한다."""
    return {
        "files": [],
        "plan": None,
        "entries": [],
        "max_depth": None,
        "exclude_dirs": (),
        "rules": [],
        "action": "symlink",
        "method": "rules",
        "allow_excerpts": False,
        "allowed_excerpt_ids": None,
        "max_chars": 500,
        "endpoint": "",
        "model": "",
        "confirm_callback": None,
        "llm_confirm_callback": None,
    }


_STATE: dict[str, Any] = _default_state()


def reset_state() -> None:
    """GUI 상태를 초기 상태로 되돌린다."""
    _STATE.clear()
    _STATE.update(_default_state())


def get_state() -> dict[str, Any]:
    """현재 GUI 상태 딕셔너리를 반환한다."""
    return _STATE


def configure_options(
    *,
    max_depth: int | None = None,
    exclude_dirs: tuple[str, ...] = (),
    rules: list[Rule] | None = None,
    action: Action = "symlink",
    method: Method = "rules",
    allow_excerpts: bool = False,
    allowed_excerpt_ids: list[str] | None = None,
    max_chars: int = 500,
    endpoint: str = "",
    model: str = "",
    confirm_callback: Callable[[str], bool] | None = None,
    llm_confirm_callback: Callable[[LLMRequest], bool] | None = None,
) -> None:
    """탐색·분류·실행 옵션을 설정한다. move 모드는 선택 시 1차 경고 확인을 거친다."""
    if confirm_callback is not None:
        _STATE["confirm_callback"] = confirm_callback
    if llm_confirm_callback is not None:
        _STATE["llm_confirm_callback"] = llm_confirm_callback

    chosen_action: Action = action
    if action == "move":
        cb = _STATE["confirm_callback"]
        if cb is None or not cb(executor.MOVE_WARNING):
            chosen_action = "symlink"

    _STATE["max_depth"] = max_depth
    _STATE["exclude_dirs"] = tuple(exclude_dirs)
    _STATE["rules"] = list(rules) if rules is not None else []
    _STATE["action"] = chosen_action
    _STATE["method"] = method
    _STATE["allow_excerpts"] = allow_excerpts
    _STATE["allowed_excerpt_ids"] = list(allowed_excerpt_ids) if allowed_excerpt_ids is not None else None
    _STATE["max_chars"] = max_chars
    _STATE["endpoint"] = endpoint
    _STATE["model"] = model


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


def select_all_files(selected: bool) -> int:
    """모든 파일의 선택 상태를 일괄 변경하고 기존 계획을 폐기한다."""
    for file in _STATE["files"]:
        file["selected"] = selected
    _STATE["plan"] = None
    return len(_STATE["files"]) if selected else 0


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

    method: Method = _STATE["method"]
    request: LLMRequest | None = None
    if method in ("llm", "hybrid"):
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
        _STATE["rules"],
        action=_STATE["action"],
        method=method,
        request=request,
        endpoint=_STATE["endpoint"],
        model=_STATE["model"],
    )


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
    return prepared


def on_execute() -> None:
    """화면의 승인 계획 -> 실행 결과 표시. TODO: executor.execute_plan 연결.

    move 최종 경고 확인, 기록 저장 경로 선택. 실패/새 충돌은 재검토 안내.
    """
    raise NotImplementedError("TODO: 승인 계획 실행 연결")


def on_history() -> None:
    """사용자가 선택한 기록 -> 이력 표 표시. TODO: journal.read_entries 연결.

    이력에서 중단 작업을 선택하면 executor.resume_job에 저장 계획과 기록 전달.
    """
    raise NotImplementedError("TODO: 실행 이력과 중단 작업 재개 연결")


def on_rollback() -> None:
    """선택된 실행 이력 -> 원클릭 원복 결과. TODO: executor.rollback_job 연결."""
    raise NotImplementedError("TODO: 선택 이력 되돌리기 연결")


def launch(*, demo: bool = False) -> None:
    """최소 화면 실행. 폴더 선택/버튼 연결만 구현; 처리 이벤트는 명시적 TODO."""
    root = tk.Tk()
    root.title("자동 파일 정리 — " + ("MOCK 데모 (실제 작업 없음)" if demo else "통합 스켈레톤"))
    root.geometry("900x600")
    source, output = tk.StringVar(), tk.StringVar()
    for label, variable in (("원본 폴더", source), ("결과 폴더", output)):
        row = ttk.Frame(root)
        row.pack(fill="x", padx=10, pady=5)
        ttk.Label(row, text=label, width=12).pack(side="left")
        ttk.Entry(row, textvariable=variable, state="readonly" if demo else "normal").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            row,
            text="선택",
            state="disabled" if demo else "normal",
            command=lambda v=variable: v.set(filedialog.askdirectory(parent=root) or v.get()),
        ).pack(side="left")

    def invoke(callback: Callable[[], None]) -> None:
        """UI 경계에서만 미구현/기본 오류를 표시한다."""
        try:
            callback()
        except (NotImplementedError, ValueError, OSError, RuntimeError) as error:
            messagebox.showinfo("처리 안내", str(error), parent=root)

    toolbar = ttk.Frame(root)
    toolbar.pack(fill="x", padx=10)
    buttons = {}
    for text, callback in (
        ("파일 탐색", lambda: on_scan(source.get())),
        ("계획 미리보기", lambda: on_preview(source.get(), output.get())),
        ("승인 항목 실행", on_execute),
        ("실행 이력", on_history),
        ("선택 이력 되돌리기", on_rollback),
    ):
        buttons[text] = ttk.Button(toolbar, text=text, command=lambda fn=callback: invoke(fn))
        buttons[text].pack(side="left")
    ttk.Label(
        root,
        text=(
            "MOCK: 파일 행 더블클릭 → 미리보기 → 오른쪽 행 더블클릭 승인 → 실행 (파일 변경 없음)"
            if demo
            else "미구현 스켈레톤: 실제 파일 작업은 수행하지 않습니다."
        ),
    ).pack(pady=8)
    files = ttk.Treeview(root, columns=("selected", "file"), show="headings", height=5)
    files.heading("selected", text="선택 (체크박스 연결 TODO)")
    files.heading("file", text="탐색된 파일")
    files.pack(fill="x", padx=10)
    comparison = ttk.Frame(root)
    comparison.pack(fill="both", expand=True, padx=10, pady=8)
    comparison_trees = []
    for title in ("정리 전", "정리 후 · 이름 충돌/경로 수정/승인 TODO"):
        panel = ttk.LabelFrame(comparison, text=title)
        panel.pack(side="left", fill="both", expand=True)
        tree = ttk.Treeview(panel)
        tree.pack(fill="both", expand=True)
        comparison_trees.append(tree)
    history = ttk.Treeview(root, columns=("status", "message"), show="headings", height=4)
    history.heading("status", text="실행 상태")
    history.heading("message", text="기록 / 충돌 안내")
    history.pack(fill="x", padx=10, pady=8)
    if demo:
        from demo import connect_gui

        connect_gui(source, output, files, *comparison_trees, history, buttons)
    root.mainloop()
