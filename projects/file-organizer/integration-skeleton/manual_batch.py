"""여러 수동 Source를 탐색하고 기존 Target별 검토·실행 화면에 연결한다."""

import copy
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from functools import partial
from pathlib import Path
from tkinter import filedialog, ttk

import folder_config
import safety
import scanner
from auto_preview import ReviewWindow, perform
from auto_review import AutoReview
from models import ExecutionResult
from watch_monitor import WatchNotice, fingerprint


def scan_sources(sources: list[str], targets: list[str], options: dict) -> list[WatchNotice]:
    config = folder_config.validate_folder_lists(sources, targets)
    notices = []
    for source in config["source_roots"]:
        for target in config["output_roots"]:
            safety.validate_roots(source, target)
        for file in scanner.scan_files(source, **options):
            inspected = scanner.inspect_event_file(source, str(Path(source) / file["rel_path"]), recursive=True)
            if (inspected is None or inspected[0]["size_bytes"] != file["size_bytes"]
                    or inspected[0]["mtime_ns"] != file["mtime_ns"]):
                raise ValueError("탐색 중 파일이 변경되었습니다. 다시 탐색하세요.")
            notices.append(WatchNotice("ready", source, file["rel_path"], file, signature=fingerprint(inspected[1])))
    return notices


class ManualBatchWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, sources: list[str], targets: list[str], *, options: dict,
                 on_results: Callable[[list[ExecutionResult]], None], endpoint: str = "", model: str = "",
                 get_connection: Callable[[], tuple[str, str]] | None = None) -> None:
        super().__init__(parent)
        self.title("manual · 여러 폴더 정리")
        self.geometry("940x650")
        self.options, self.on_results = copy.deepcopy(options), on_results
        self.endpoint, self.model = endpoint, model
        self.get_connection = get_connection
        self.review_window: ReviewWindow | None = None
        self.busy = False
        self.outbox = queue.Queue()
        self.notices: dict[str, WatchNotice] = {}
        self.status = tk.StringVar(self, value="Source와 Target을 추가한 뒤 파일 탐색을 누르세요.")
        self.inputs = []
        self.boxes = []
        for label, paths in (("Source", sources), ("Target", targets)):
            panel = ttk.LabelFrame(self, text=label)
            panel.pack(fill="x", padx=10, pady=4)
            box = tk.Listbox(panel, height=3, exportselection=False, selectmode="extended")
            box.pack(side="left", fill="x", expand=True)
            for path in paths:
                box.insert("end", path)
            self.boxes.append(box)
            self.inputs.append(box)
            for text, callback in (("폴더 추가", partial(self.add_folder, box)),
                                   ("선택 삭제", partial(self.remove_folders, box))):
                button = ttk.Button(panel, text=text, command=callback)
                button.pack(side="left", padx=4)
                self.inputs.append(button)
        ttk.Label(self, text="이번 수동 작업에만 적용됩니다. default 폴더 설정은 변경하지 않습니다.\n"
                            "메인 화면의 탐색 조건을 사용합니다. 파일 또는 Source 행을 더블클릭해 선택하세요.").pack()
        controls = ttk.Frame(self)
        controls.pack(fill="x", padx=10, pady=6)
        for text, callback in (("파일 탐색", self.scan), ("전체 선택", lambda: self.select_all(True)),
                               ("전체 해제", lambda: self.select_all(False)), ("선택 파일 검토", self.open_review)):
            button = ttk.Button(controls, text=text, command=callback)
            button.pack(side="left", padx=3)
            self.inputs.append(button)
        ttk.Label(self, text="여러 Source를 선택하면 위에서부터 하나씩 검토합니다. 검토 창을 닫고 다음 묶음을 여세요.").pack()
        self.tree = ttk.Treeview(self, columns=("selected",), selectmode="extended")
        self.tree.heading("#0", text="Source / 파일 상대 경로")
        self.tree.heading("selected", text="선택")
        self.tree.column("selected", width=70, stretch=False)
        self.tree.pack(fill="both", expand=True, padx=10, pady=5)
        self.tree.bind("<Double-1>", self.toggle)
        ttk.Label(self, textvariable=self.status, wraplength=900).pack(fill="x", padx=10, pady=6)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self.on_destroy)
        self.poll_id = self.after(50, self.poll)

    def review_open(self) -> bool:
        return self.review_window is not None and self.review_window.winfo_exists()

    def locked(self) -> bool:
        return self.busy or self.review_open()

    def clear_scan(self) -> None:
        self.notices.clear()
        self.tree.delete(*self.tree.get_children())
        self.status.set("폴더 목록이 변경되었습니다. 파일을 다시 탐색하세요.")

    def add_folder(self, box: tk.Listbox) -> None:
        if self.locked():
            return
        path = filedialog.askdirectory(parent=self, mustexist=True)
        if path and Path(path) not in [Path(value) for value in box.get(0, "end")]:
            box.insert("end", path)
            self.clear_scan()

    def remove_folders(self, box: tk.Listbox) -> None:
        if self.locked():
            return
        if box.curselection():
            for index in reversed(box.curselection()):
                box.delete(index)
            self.clear_scan()

    def set_controls(self) -> None:
        for widget in self.inputs:
            widget.configure(state="disabled" if self.locked() else "normal")

    def scan(self) -> None:
        if self.locked():
            return
        self.clear_scan()
        self.busy = True
        self.set_controls()
        self.status.set("모든 Source의 파일을 탐색하는 중입니다…")
        operation = partial(scan_sources, *(list(box.get(0, "end")) for box in self.boxes), self.options)
        threading.Thread(target=perform, args=(self.outbox, "scan", operation), daemon=True).start()

    def mark(self) -> None:
        for row, notice in self.notices.items():
            self.tree.set(row, "selected", "☑" if notice.file["selected"] else "☐")
        for source in self.tree.get_children():
            values = {self.notices[row].file["selected"] for row in self.tree.get_children(source)}
            self.tree.set(source, "selected", "☑" if values == {True} else "◐" if True in values else "☐")

    def toggle(self, event: tk.Event) -> None:
        if self.locked():
            return
        row = self.tree.identify_row(event.y)
        rows = [row] if row in self.notices else self.tree.get_children(row) if row else ()
        selected = not all(self.notices[item].file["selected"] for item in rows)
        for item in rows:
            self.notices[item].file["selected"] = selected
        self.mark()

    def select_all(self, selected: bool) -> None:
        if not self.locked():
            for notice in self.notices.values():
                notice.file["selected"] = selected
            self.mark()

    def open_review(self) -> None:
        if self.locked():
            if self.review_open():
                self.review_window.lift()
            return
        selected = [notice for notice in self.notices.values() if notice.file["selected"]]
        if not selected:
            self.status.set("검토할 파일을 하나 이상 선택하세요.")
            return
        source = selected[0].source_root
        batch = [notice for notice in selected if notice.source_root == source]
        review = AutoReview(batch, list(self.boxes[1].get(0, "end")),
                            source_roots=list(self.boxes[0].get(0, "end")))
        self.review_window = ReviewWindow(self, review, on_results=self.on_results, on_status=self.remember_server,
                                          connection=self.get_connection() if self.get_connection else None)
        self.review_window.title(f"수동 정리 · {source}")
        if self.endpoint and self.get_connection is None:
            self.review_window.endpoint.set(self.endpoint)
        if self.model and self.get_connection is None:
            self.review_window.model.set(self.model)
        # 검토에 넘긴 묶음만 선택 해제한다. 나머지 Source 선택은 다음 검토까지 유지한다.
        for notice in batch:
            notice.file["selected"] = False
        self.mark()
        self.status.set(f"검토 중: {source} · {len(batch)}개 / 다음 검토 대기 {len(selected) - len(batch)}개")
        self.set_controls()

    def remember_server(self, _message: str) -> None:
        self.endpoint = self.review_window.endpoint.get().strip()
        self.model = self.review_window.model.get().strip()

    def poll(self) -> None:
        try:
            _, notices, error = self.outbox.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            if error is not None:
                self.status.set(f"탐색 실패: {error}")
            else:
                roots = {}
                for index, notice in enumerate(notices):
                    if notice.source_root not in roots:
                        roots[notice.source_root] = self.tree.insert("", "end", text=notice.source_root, open=True)
                    row = self.tree.insert(roots[notice.source_root], "end", iid=f"file:{index}", text=notice.rel_path)
                    self.notices[row] = notice
                self.mark()
                self.status.set(f"파일 {len(notices)}개를 찾았습니다. 정리할 파일을 선택하세요.")
        self.set_controls()
        self.poll_id = self.after(50, self.poll)

    def close(self) -> None:
        if self.review_open() and self.review_window.busy:
            self.status.set("검토 창의 진행 중 작업이 끝난 뒤 닫아 주세요.")
            return
        self.destroy()

    def on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self.after_cancel(self.poll_id)
