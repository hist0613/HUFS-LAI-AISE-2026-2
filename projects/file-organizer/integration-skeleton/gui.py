"""Role D: tkinter 기본 화면과 이벤트 자리. 처리 로직은 공통 핵심 모듈에 둔다."""

import tkinter as tk
from collections.abc import Callable
from tkinter import filedialog, messagebox, ttk

import folder_config
from folder_settings import FolderSettings
from watch_panel import WatchWindow
from app_session import AppSession
from background_ui import BackgroundUI
from ui_tooltip import Tooltip


def on_scan(source_root: str) -> None:
    """절대 원본 경로 -> 파일 체크 목록 갱신. TODO: scanner.scan_files 연결.

    max_depth/exclude_dirs 입력, selected 체크 변경은 화면에서 관리한다.
    """
    raise NotImplementedError("TODO: 탐색 결과 표시와 체크박스 선택 연결")


def on_preview(source_root: str, output_root: str) -> None:
    """두 절대 루트 -> 미승인 계획과 전후 트리 표시. TODO: workflow.create_plan.

    TODO: LLM 요청 준비, symlink/move 선택, 본문 읽기 허용.
    content.build_llm_request 결과를 전송 전에 보여주고 동의받는다.
    경로 수정은 workflow.prepare_review 재호출; 확정 경로에만 항목별 승인.
    move 선택 시 MOVE_WARNING 확인. 계획 저장/불러오기 버튼도 이 화면에 연결.
    """
    raise NotImplementedError("TODO: 계획 생성, 비교, 수정, 승인 화면 연결")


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


def launch(*, demo: bool = False, background: bool = False, session: AppSession | None = None) -> None:
    """최소 화면 실행. 폴더 선택/버튼 연결만 구현; 처리 이벤트는 명시적 TODO."""
    root = tk.Tk()
    if background:
        root.withdraw()
    root.title("JAPA · " + ("MOCK 데모 (실제 작업 없음)" if demo else "파일 정리"))
    root.geometry("1000x800")
    source, output = tk.StringVar(root), tk.StringVar(root)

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
                                           on_state=sync_watch)
                watch_window.auto_review.set(True)
                watch_window.protocol("WM_DELETE_WINDOW", watch_window.withdraw)
                watch_window.withdraw()
            return watch_window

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
        ttk.Button(row, text="폴더 선택", state="disabled" if demo else "normal",
                   command=lambda v=variable: v.set(filedialog.askdirectory(parent=root) or v.get())).pack(side="left")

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
        Tooltip(buttons[text], "MOCK 데모: 실제 파일을 변경하지 않습니다." if demo
                else "이 수동 기능은 아직 연결 준비 중입니다.")
    if demo:
        Tooltip(manual_title, "MOCK: 파일 행 더블클릭 → 미리보기 → 오른쪽 행 더블클릭 승인 → 실행 (파일 변경 없음)")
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
    history = ttk.Treeview(manual, columns=("status", "message"), show="headings", height=4)
    history.heading("status", text="실행 상태")
    history.heading("message", text="기록 / 충돌 안내")
    history.pack(fill="x", padx=10, pady=8)
    if demo:
        from demo import connect_gui

        connect_gui(source, output, files, *comparison_trees, history, buttons)
    root.mainloop()
