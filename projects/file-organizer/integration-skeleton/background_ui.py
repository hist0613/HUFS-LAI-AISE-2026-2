"""Tk 메인 루프를 유지하면서 창 숨기기와 감시 종료를 분리한다."""

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from app_session import AppSession
from watch_panel import WatchWindow
from ui_tooltip import Tooltip


class BackgroundUI:
    def __init__(self, root: tk.Tk, session: AppSession | None,
                 get_watch: Callable[[], WatchWindow | None], *, controls_parent: tk.Misc | None = None) -> None:
        self.root, self.session, self.get_watch = root, session, get_watch
        self.quitting = False
        self.status = tk.StringVar(root, value="")
        row = ttk.Frame(controls_parent if controls_parent is not None else root)
        row.pack(fill="x", padx=10, pady=5)
        hide_button = ttk.Button(row, text="창 숨기기 · 감시 유지", command=self.hide)
        hide_button.pack(side="left")
        Tooltip(hide_button, "프로그램 완전 종료를 클릭하면 감시도 종료됩니다. 감시를 원한다면 ‘창 숨기기 · 감시 유지’를 클릭하세요.")
        quit_button = ttk.Button(row, text="완전 종료", command=self.quit)
        quit_button.pack(side="left", padx=5)
        Tooltip(quit_button, "프로그램 완전 종료를 클릭하면 감시도 종료됩니다. 감시를 원한다면 ‘창 숨기기 · 감시 유지’를 클릭하세요.")
        ttk.Label(row, textvariable=self.status).pack(side="left")
        root.protocol("WM_DELETE_WINDOW", self.close_window)
        self.poll_id = root.after(200, self.poll)
        root.bind("<Destroy>", self.on_destroy, add="+")

    def watch(self) -> WatchWindow | None:
        watch = self.get_watch()
        return watch if watch is not None and watch.winfo_exists() else None

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        watch = self.watch()
        if watch is not None:
            watch.deiconify()
            watch.lift()

    def hide(self) -> None:
        watch = self.watch()
        if watch is None or watch.phase == "stopped":
            self.status.set("감시를 먼저 시작하세요. 종료하려면 완전 종료를 선택하세요.")
            return
        watch.withdraw()
        self.root.withdraw()

    def close_window(self) -> None:
        watch = self.watch()
        if watch is not None and watch.phase != "stopped":
            self.hide()
        else:
            self.quit()

    def quit(self) -> None:
        self.quitting = True
        watch = self.watch()
        if watch is not None:
            watch.auto_review.set(False)
        self.status.set("진행 중 작업과 감시 자원 정리를 기다리는 중입니다…")
        self.show()

    def poll(self) -> None:
        if self.session is not None:
            try:
                commands = self.session.commands()
            except OSError as error:
                self.status.set(f"창 제어 요청을 읽지 못했습니다: {error}")
                self.show()
            else:
                if "quit" in commands:
                    self.quit()
                elif "show" in commands:
                    self.show()
        watch = self.watch()
        if self.quitting:
            review = watch.review_window if watch is not None else None
            # 실행 직전 검증도 busy에 포함된다. 실행 스레드를 중간에 끊지 않는다.
            busy = review is not None and review.winfo_exists() and review.busy
            if not busy:
                if watch is not None:
                    watch.stop()
                if watch is None or (watch.phase == "stopped" and
                                     (watch.session_thread is None or not watch.session_thread.is_alive())):
                    self.root.destroy()
                    return
        elif watch is not None and watch.phase == "stopped" and self.root.state() == "withdrawn":
            # 숨겨진 상태에서 권한·폴더·감시 오류가 나면 상태를 볼 수 있게 복원한다.
            self.show()
        self.poll_id = self.root.after(200, self.poll)

    def on_destroy(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self.root.after_cancel(self.poll_id)
