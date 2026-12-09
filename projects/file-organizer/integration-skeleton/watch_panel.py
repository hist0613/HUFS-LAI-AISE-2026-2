"""신규 파일 감지와 요청별 전송 동의·분류 검토 창을 연결한다."""

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

import folder_config
from watch_monitor import FileMonitor, WatchNotice
from auto_review import AutoReview
from auto_preview import ReviewWindow
from ui_tooltip import Tooltip
from models import ExecutionResult


def run_session(sources: list[str], targets: list[str], recursive: bool,
                stop: threading.Event, notices: queue.Queue) -> None:
    monitor = None
    try:
        config = folder_config.validate_folder_lists(sources, targets)
        if stop.is_set():
            return
        monitor = FileMonitor(config["source_roots"], notices, recursive=recursive)
        monitor.start()
        notices.put(WatchNotice("started"))
        while not stop.wait(0.2):
            if not monitor.is_running():
                raise RuntimeError("감시 작업이 중단되었습니다. 폴더와 접근 권한을 확인하세요")
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        notices.put(WatchNotice("error", message=f"감시 실패: {error}"))
    finally:
        if monitor is not None:
            try:
                monitor.stop()
            except RuntimeError as error:
                notices.put(WatchNotice("error", message=str(error)))
                # 종료가 지연되면 이 관리 스레드에서 기다린다. GUI에는 완료로 표시하지 않는다.
                for thread in (monitor.observer, monitor.worker):
                    if thread is not None and thread.ident is not None:
                        thread.join()
        notices.put(WatchNotice("stopped"))


class WatchWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, configuration: Callable[[], tuple[list[str], list[str]]], *,
                 on_state: Callable[[str, str], None] | None = None,
                 on_results: Callable[[list[ExecutionResult]], None] | None = None,
                 get_connection: Callable[[], tuple[str, str]] | None = None) -> None:
        super().__init__(parent)
        self.title("감지된 파일")
        self.geometry("850x450")
        self.configuration = configuration
        self.on_state = on_state
        self.on_results = on_results
        self.get_connection = get_connection
        self.phase = "stopped"
        self.stop_detail = ""
        self.closed = False
        self.session_thread: threading.Thread | None = None
        self.notices = queue.Queue()
        self.stop_requested = threading.Event()
        self.ready: dict[tuple[str, str], WatchNotice] = {}
        self.rows: dict[tuple[str, str], str] = {}
        self.review_window: ReviewWindow | None = None
        self.handled: set[tuple] = set()
        self.auto_review = tk.BooleanVar(self, value=False)
        self.status = tk.StringVar(self, value="감시 꺼짐")
        options = ttk.Frame(self)
        options.pack(fill="x", padx=10, pady=10)
        self.review_button = ttk.Button(options, text="선택 파일 다시 검토", command=self.open_review, state="disabled")
        self.review_button.pack(side="left")
        Tooltip(self.review_button, "검토 창을 닫은 파일을 목록에서 선택한 뒤 다시 여세요. 서버 전송 동의와 파일 실행 승인은 다시 확인합니다.")
        self.tree = ttk.Treeview(self, columns=("source", "path", "state"), show="headings")
        for key, label in (("source", "Source"), ("path", "신규 파일"), ("state", "상태")):
            self.tree.heading(key, text=label)
        self.tree.pack(fill="both", expand=True, padx=10, pady=10)
        ttk.Label(self, textvariable=self.status, wraplength=810).pack(fill="x", padx=10, pady=5)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self.on_destroy)
        self.poll_id = self.after(100, self.poll)

    def sync_controls(self) -> None:
        self.review_button.configure(state="normal" if self.phase == "running" and self.ready else "disabled")
        if self.on_state is not None:
            self.on_state(self.phase, self.status.get())

    def start(self) -> None:
        if self.phase != "stopped":
            return
        sources, targets = self.configuration()
        self.notices = queue.Queue()
        self.stop_requested = threading.Event()
        self.ready.clear()
        self.handled.clear()
        self.rows.clear()
        self.tree.delete(*self.tree.get_children())
        self.phase = "starting"
        self.stop_detail = ""
        self.status.set("감시 시작 중…")
        self.sync_controls()
        # Source 하위 폴더의 파일도 기본으로 감시한다. Tk 객체는 작업 스레드에 넘기지 않는다.
        self.session_thread = threading.Thread(target=run_session, args=(sources[:], targets[:], True,
                         self.stop_requested, self.notices), daemon=True, name="japa-watch-session")
        self.session_thread.start()

    def stop(self) -> None:
        self.invalidate_review()
        self.stop_requested.set()
        self.ready.clear()
        if self.phase != "stopped":
            self.phase = "stopping"
            self.status.set("감시 종료 중…")
        self.sync_controls()

    def configuration_changed(self) -> None:
        self.stop()
        self.rows.clear()
        self.tree.delete(*self.tree.get_children())
        self.stop_detail = "폴더 설정이 변경되었습니다. 폴더 감시하기를 다시 체크하세요."
        self.status.set(self.stop_detail)
        self.sync_controls()

    def poll(self) -> None:
        if self.closed:
            return
        for _ in range(100):
            try:
                notice = self.notices.get_nowait()
            except queue.Empty:
                break
            key = notice.source_root, notice.rel_path
            if notice.kind == "started" and self.phase == "starting":
                self.phase = "running"
                self.status.set("감시 중 · 새 파일이 안정화되면 목록에 표시합니다.")
            elif notice.kind == "stopped":
                self.invalidate_review()
                self.phase = "stopped"
                self.ready.clear()
                self.status.set("감시 종료" + (" · " + self.stop_detail if self.stop_detail else ""))
            elif notice.kind == "error":
                self.stop_detail = notice.message
                self.status.set(notice.message)
            elif notice.kind == "ready" and self.phase == "running":
                previous = self.ready.get(key)
                if previous is not None and previous.signature == notice.signature:
                    continue
                self.ready[key] = notice
                values = (notice.source_root, notice.rel_path, "감지 완료 · 미전송")
                if key in self.rows:
                    self.tree.item(self.rows[key], values=values)
                else:
                    self.rows[key] = self.tree.insert("", "end", values=values)
            elif notice.kind == "invalidated":
                if self.review_window is not None and self.review_window.winfo_exists():
                    review = self.review_window.review
                    if not review.attempted and any((item.source_root, item.rel_path) == key for item in review.notices):
                        self.review_window.invalidate()
                previous = self.ready.pop(key, None)
                if previous is not None:
                    self.handled.discard((key, previous.signature))
                if key in self.rows:
                    self.tree.item(self.rows[key], values=(*key, notice.message))
        self.sync_controls()
        if self.auto_review.get() and self.phase == "running":
            self.open_review(automatic=True)
        self.poll_id = self.after(100, self.poll)

    def invalidate_review(self) -> None:
        if self.review_window is not None and self.review_window.winfo_exists():
            self.review_window.invalidate()

    def open_review(self, *, automatic: bool = False) -> None:
        current = self.review_window
        if current is not None and current.winfo_exists():
            if current.busy or current.review.attempted or not current.review.cancelled.is_set():
                if not automatic:
                    current.lift()
                return
        if self.phase != "running":
            self.status.set("감시 중인 신규 파일만 분류 검토할 수 있습니다.")
            return
        selected_rows = set(self.tree.selection())
        candidates = [notice for key, notice in self.ready.items()
                      if (not automatic and self.rows.get(key) in selected_rows)
                      or (automatic and (key, notice.signature) not in self.handled)]
        if not candidates:
            if not automatic:
                self.status.set("분류할 신규 파일을 목록에서 선택하세요.")
            return
        root = candidates[0].source_root
        batch = [notice for notice in candidates if notice.source_root == root]
        sources, targets = self.configuration()
        try:
            review = AutoReview(batch, targets, source_roots=sources)
        except ValueError as error:
            self.status.set(str(error))
            return
        if current is not None and current.winfo_exists():
            current.close()
        self.handled.update(((notice.source_root, notice.rel_path), notice.signature) for notice in batch)

        def set_review_status(message: str) -> None:
            if self.closed or not self.tree.winfo_exists():
                return
            for notice in batch:
                key = notice.source_root, notice.rel_path
                if self.ready.get(key) is notice:
                    self.tree.item(self.rows[key], values=(*key, message))

        self.review_window = ReviewWindow(self, review, on_results=self.on_results, on_status=set_review_status,
                                          connection=self.get_connection() if self.get_connection else None)

    def shutdown(self) -> None:
        if not self.closed:
            self.invalidate_review()
            self.closed = True
            self.stop_requested.set()
            self.ready.clear()
            self.after_cancel(self.poll_id)

    def on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self.shutdown()

    def close(self) -> None:
        self.shutdown()
        self.destroy()
