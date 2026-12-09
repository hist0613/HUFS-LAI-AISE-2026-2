"""기본 폴더 선택 화면. 트리는 사용자가 선택한 탐색 루트 안에서만 펼친다."""

import os
import queue
import stat
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import folder_config


def list_subdirectories(directory: Path, root: Path) -> list[Path]:
    """한 단계만 탐색한다. 재분석 지점은 따라가지 않고 접근 실패를 전달한다."""
    metadata = directory.lstat()
    excluded = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
    if (not stat.S_ISDIR(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & excluded
            or not directory.resolve(strict=True).is_relative_to(root)):
        raise ValueError("탐색 범위 안의 일반 폴더를 선택하세요")
    result = []
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.startswith(".") or entry.name.casefold() == "desktop.ini":
                continue
            metadata = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(metadata.st_mode) and not getattr(metadata, "st_file_attributes", 0) & excluded:
                result.append(Path(entry.path))
    return sorted(result, key=lambda path: (path.name.casefold(), path.name))


def browse_worker(jobs: queue.Queue, results: queue.Queue, stopped: threading.Event) -> None:
    # tkinter 객체를 보관하지 않아 창을 닫은 뒤에도 UI 객체가 작업 스레드에서 해제되지 않는다.
    while not stopped.is_set():
        job = jobs.get()
        if job is None or stopped.is_set():
            return
        generation, node, path, root = job
        try:
            result = list_subdirectories(path, root)
        except (ValueError, OSError) as error:
            result = error
        results.put((generation, node, result))


class FolderSettings(tk.Toplevel):
    def __init__(self, parent: tk.Misc, source: list[str], output: list[str],
                 on_saved: Callable[[list[str], list[str]], None]) -> None:
        super().__init__(parent)
        self.title("default 폴더 설정 · 자동 분류")
        self.geometry("820x680")
        self.transient(parent)
        self.on_saved = on_saved
        self.source = tk.Listbox(self, height=3, exportselection=False)
        self.output = tk.Listbox(self, height=3, exportselection=False)
        for box, paths in ((self.source, source), (self.output, output)):
            for path in paths:
                box.insert("end", path)
        self.status = tk.StringVar(self, value="탐색 시작 폴더를 선택한 뒤 하위 폴더를 펼치세요.")
        self.paths: dict[str, Path] = {}
        self.loaded: set[str] = set()
        self.pending: set[str] = set()
        self.generation = 0
        self.closed = False
        self.jobs = queue.Queue()
        self.results = queue.Queue()
        self.stopped = threading.Event()
        ttk.Button(self, text="탐색 시작 폴더 선택", command=self.choose_root).pack(anchor="w", padx=10, pady=8)
        panel = ttk.Frame(self)
        panel.pack(fill="both", expand=True, padx=10)
        self.tree = ttk.Treeview(panel, selectmode="browse", show="tree")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewOpen>>", self.expand)
        choices = ttk.Frame(self)
        choices.pack(fill="x", padx=10, pady=6)
        for label, box in (("Source", self.source), ("Target", self.output)):
            ttk.Button(choices, text=f"선택 폴더를 {label}에 추가",
                       command=lambda value=box: self.assign(value)).pack(side="left")
            row = ttk.Frame(self)
            row.pack(fill="x", padx=10, pady=3)
            ttk.Label(row, text="감시할 폴더 (Source)" if label == "Source" else "정리할 위치 (Target)").pack(side="left")
            ttk.Button(row, text="선택 항목 삭제", command=lambda value=box: self.remove(value)).pack(side="right")
            box.pack(fill="x", padx=10)
        ttk.Label(self, text="자동 분류용 폴더입니다. 감시 중 새로 들어온 파일의 목적지를 Target 중에서 결정합니다.").pack()
        ttk.Label(self, textvariable=self.status, wraplength=680).pack(fill="x", padx=10, pady=5)
        ttk.Label(self, text="폴더 저장은 자동 감시 또는 외부 전송 동의가 아닙니다.").pack()
        actions = ttk.Frame(self)
        actions.pack(pady=8)
        for label, callback in (("저장", self.save), ("초기화", self.reset), ("닫기", self.close)):
            ttk.Button(actions, text=label, command=callback).pack(side="left", padx=5)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self.on_destroy)
        threading.Thread(target=browse_worker, args=(self.jobs, self.results, self.stopped),
                         daemon=True, name="japa-folder-browser").start()
        self.poll_id = self.after(50, self.poll)

    def choose_root(self) -> None:
        selected = filedialog.askdirectory(parent=self, title="트리 탐색을 시작할 폴더", mustexist=True)
        if selected:
            try:
                self.set_root(Path(selected))
            except (ValueError, OSError) as error:
                self.status.set(f"폴더 선택 실패: {error}")

    def set_root(self, path: Path) -> None:
        root = path.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("존재하는 폴더를 선택하세요")
        self.generation += 1
        self.root_path = root
        self.tree.delete(*self.tree.get_children())
        self.paths.clear()
        self.loaded.clear()
        self.pending.clear()
        node = self.add_node("", root)
        self.tree.selection_set(node)
        self.tree.focus(node)
        self.tree.item(node, open=True)
        self.expand()

    def add_node(self, parent: str, path: Path) -> str:
        node = self.tree.insert(parent, "end", text=path.name if parent else str(path))
        self.paths[node] = path
        self.tree.insert(node, "end", text="펼쳐서 확인")
        return node

    def expand(self, event: tk.Event | None = None) -> None:
        node = self.tree.focus()
        if node not in self.paths or node in self.loaded or node in self.pending:
            return
        self.pending.add(node)
        self.status.set("폴더 목록을 읽는 중입니다…")
        self.jobs.put((self.generation, node, self.paths[node], self.root_path))

    def poll(self) -> None:
        if self.closed:
            return
        while True:
            try:
                generation, node, result = self.results.get_nowait()
            except queue.Empty:
                break
            if generation != self.generation or node not in self.paths:
                continue
            self.pending.discard(node)
            if isinstance(result, Exception):
                self.status.set(f"폴더 탐색 실패: {result}. 접었다 펼치면 재시도합니다.")
                continue
            self.tree.delete(*self.tree.get_children(node))
            for path in result:
                self.add_node(node, path)
            self.loaded.add(node)
            self.status.set("폴더를 선택하고 Source 또는 Target으로 지정하세요.")
        self.poll_id = self.after(50, self.poll)

    def assign(self, variable: tk.Listbox) -> None:
        selection = self.tree.selection()
        if selection and selection[0] in self.paths:
            path = str(self.paths[selection[0]])
            if path not in variable.get(0, "end"):
                variable.insert("end", path)
        else:
            self.status.set("트리에서 폴더를 선택하세요.")

    def remove(self, box: tk.Listbox) -> None:
        for index in reversed(box.curselection()):
            box.delete(index)

    def save(self) -> None:
        try:
            config = folder_config.save_folder_lists(list(self.source.get(0, "end")), list(self.output.get(0, "end")))
        except (ValueError, OSError) as error:
            self.status.set(f"설정 저장 실패: {error}")
            return
        self.on_saved(config["source_roots"], config["output_roots"])
        self.close()

    def reset(self) -> None:
        if not messagebox.askyesno("기본 폴더 초기화", "저장된 기본 폴더 설정을 지울까요?", parent=self):
            return
        try:
            folder_config.reset_config()
        except OSError as error:
            self.status.set(f"설정 초기화 실패: {error}")
            return
        self.source.delete(0, "end")
        self.output.delete(0, "end")
        self.on_saved([], [])
        self.status.set("기본 폴더 설정을 초기화했습니다. 실제 폴더와 파일은 유지됩니다.")

    def stop(self) -> None:
        if not self.closed:
            self.closed = True
            self.stopped.set()
            self.jobs.put(None)
            self.after_cancel(self.poll_id)

    def on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self.stop()

    def close(self) -> None:
        self.stop()
        self.destroy()
