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
    def __init__(self, parent: tk.Misc, configuration: Callable[[], tuple[list[str], list[str]]]) -> None:
        super().__init__(parent)
        self.title("신규 파일 감시")
        self.geometry("850x450")
        self.configuration = configuration
        self.phase = "stopped"
        self.closed = False
        self.session_thread: threading.Thread | None = None
        self.notices = queue.Queue()
        self.stop_requested = threading.Event()
        self.ready: dict[tuple[str, str], WatchNotice] = {}
        self.rows: dict[tuple[str, str], str] = {}
        self.review_window: ReviewWindow | None = None
        self.handled: set[tuple] = set()
        self.auto_review = tk.BooleanVar(self, value=False)
        self.status = tk.StringVar(self, value="저장된 모든 Source를 감시합니다. 프로그램 종료 시 감시도 종료됩니다.")
        self.recursive = tk.BooleanVar(self, value=False)
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=10, pady=10)
        self.start_button = ttk.Button(bar, text="감시 시작", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(bar, text="감시 종료", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=5)
        self.recursive_box = ttk.Checkbutton(bar, text="하위 폴더 포함", variable=self.recursive)
        self.recursive_box.pack(side="left")
        options = ttk.Frame(self)
        options.pack(fill="x", padx=10)
        ttk.Checkbutton(options, text="새 파일 자동 분류 검토 창 표시", variable=self.auto_review).pack(side="left")
        ttk.Button(options, text="선택 파일 분류 검토", command=self.open_review).pack(side="left", padx=5)
        ttk.Label(self, text="분류 요청마다 서버와 전송 내용을 확인합니다. 승인 전에는 파일을 변경하지 않습니다.").pack()
        self.tree = ttk.Treeview(self, columns=("source", "path", "state"), show="headings")
        for key, label in (("source", "Source"), ("path", "신규 파일"), ("state", "상태")):
            self.tree.heading(key, text=label)
        self.tree.pack(fill="both", expand=True, padx=10, pady=10)
        ttk.Label(self, textvariable=self.status, wraplength=810).pack(fill="x", padx=10, pady=5)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self.on_destroy)
        self.poll_id = self.after(100, self.poll)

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
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.recursive_box.configure(state="disabled")
        self.status.set("감시 시작 중…")
        # Tk 객체를 작업 스레드에 넘기지 않는다.
        self.session_thread = threading.Thread(target=run_session, args=(sources[:], targets[:], self.recursive.get(),
                         self.stop_requested, self.notices), daemon=True, name="japa-watch-session")
        self.session_thread.start()

    def stop(self) -> None:
        self.invalidate_review()
        self.stop_requested.set()
        self.ready.clear()
        if self.phase != "stopped":
            self.phase = "stopping"
            self.status.set("감시 종료 중…")
        self.stop_button.configure(state="disabled")

    def configuration_changed(self) -> None:
        self.stop()
        self.rows.clear()
        self.tree.delete(*self.tree.get_children())
        self.status.set("폴더 설정이 변경되었습니다. 감시 종료 후 다시 시작하세요.")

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
                self.start_button.configure(state="normal")
                self.stop_button.configure(state="disabled")
                self.recursive_box.configure(state="normal")
                self.ready.clear()
                self.status.set("감시 종료 · " + self.status.get())
            elif notice.kind == "error":
                self.status.set(notice.message)
            elif notice.kind == "ready" and self.phase == "running":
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
                self.ready.pop(key, None)
                if key in self.rows:
                    self.tree.item(self.rows[key], values=(*key, notice.message))
        if self.auto_review.get() and self.phase == "running":
            self.open_review(automatic=True)
        self.poll_id = self.after(100, self.poll)

    def invalidate_review(self) -> None:
        if self.review_window is not None and self.review_window.winfo_exists():
            self.review_window.invalidate()

    def open_review(self, *, automatic: bool = False) -> None:
        if self.review_window is not None and self.review_window.winfo_exists():
            if not automatic:
                self.review_window.lift()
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
        self.handled.update(((notice.source_root, notice.rel_path), notice.signature) for notice in batch)
        self.review_window = ReviewWindow(self, review)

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
