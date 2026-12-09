"""감지 파일의 요청 검토와 정리 전후 Treeview. 처리 작업은 별도 스레드에서 수행한다."""

import copy
import json
import os
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from functools import partial
from pathlib import Path, PurePosixPath
from tkinter import filedialog, messagebox, simpledialog, ttk

from auto_review import AutoReview
from classifier import DEFAULT_LLM_ENDPOINT, DEFAULT_LLM_MODEL
from executor import MOVE_WARNING
from models import ExecutionResult


def perform(outbox: queue.Queue, name: str, operation: Callable[[], object]) -> None:
    try:
        outbox.put((name, operation(), None))
    except Exception as error:
        # UI 경계에 전달한다. 실패를 성공이나 빈 계획으로 바꾸지 않는다.
        outbox.put((name, None, error))


class ReviewWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, review: AutoReview, *,
                 on_results: Callable[[list[ExecutionResult]], None] | None = None,
                 on_status: Callable[[str], None] | None = None) -> None:
        super().__init__(parent)
        self.title("신규 파일 분류 · 전송 동의 및 정리 계획 검토")
        self.geometry("1050x720")
        self.review = review
        self.on_results = on_results
        self.on_status = on_status
        self.outbox = queue.Queue()
        self.closed, self.busy = False, False
        self.stage = "preparing"
        self.endpoint = tk.StringVar(self, value=os.environ.get("JAPA_LLM_ENDPOINT", DEFAULT_LLM_ENDPOINT))
        self.model = tk.StringVar(self, value=os.environ.get("JAPA_LLM_MODEL", DEFAULT_LLM_MODEL))
        self.mode = tk.StringVar(self, value="symlink")
        self.status = tk.StringVar(self, value="신규 파일과 Target 구조를 확인하는 중입니다…")
        self.inputs = []
        for label, variable in (("전송할 서버 endpoint", self.endpoint), ("모델", self.model)):
            row = ttk.Frame(self)
            row.pack(fill="x", padx=10, pady=3)
            ttk.Label(row, text=label, width=24).pack(side="left")
            entry = ttk.Entry(row, textvariable=variable)
            entry.pack(fill="x", expand=True)
            self.inputs.append(entry)
        row = ttk.Frame(self)
        row.pack(fill="x", padx=10)
        ttk.Label(row, text="정리 방식").pack(side="left")
        self.mode_box = ttk.Combobox(row, textvariable=self.mode, values=("symlink", "move"), state="readonly", width=12)
        self.mode_box.pack(side="left")
        ttk.Label(row, text="기본값: 심링크 · 실제 이동은 move 선택 및 최종 확인 필요").pack(side="left", padx=8)
        ttk.Label(self, text="아래 파일 메타데이터와 Target 이름·하위 폴더 구조만 전송합니다. 본문은 전송하지 않습니다.").pack(pady=5)
        self.payload = tk.Text(self, height=7, wrap="word", state="disabled")
        self.payload.pack(fill="x", padx=10)
        self.send_button = ttk.Button(self, text="위 내용을 이 서버에 전송하는 데 동의하고 분류", command=self.send)
        self.send_button.pack(pady=6)
        ttk.Label(self, textvariable=self.status, wraplength=1000).pack(fill="x", padx=10, pady=5)
        comparison = ttk.Frame(self)
        comparison.pack(fill="both", expand=True, padx=10)
        trees = []
        for title in ("정리 전", "정리 후 · 최종 경로 및 이름 충돌 해결 결과"):
            box = ttk.LabelFrame(comparison, text=title)
            box.pack(side="left", fill="both", expand=True)
            tree = ttk.Treeview(box, columns=("state",), show="tree headings", selectmode="extended")
            tree.heading("#0", text="폴더 / 파일")
            tree.heading("state", text="승인 · 이름 변경")
            tree.column("state", width=140)
            tree.pack(fill="both", expand=True)
            trees.append(tree)
        self.before_tree, self.after_tree = trees
        self.positions: dict[str, tuple[int, int]] = {}
        self.after_tree.bind("<<TreeviewSelect>>", self.show_reason)
        self.reason = tk.StringVar(self, value="항목을 선택하면 분류 이유가 표시됩니다.")
        ttk.Label(self, textvariable=self.reason, wraplength=1000).pack(fill="x", padx=10, pady=4)
        controls = ttk.Frame(self)
        self.controls = controls
        controls.pack(pady=5)
        self.approve_button = ttk.Button(controls, text="선택 항목 승인", command=lambda: self.approve(True))
        self.exclude_button = ttk.Button(controls, text="선택 항목 제외", command=lambda: self.approve(False))
        self.edit_button = ttk.Button(controls, text="선택 목적지 수정", command=self.edit)
        self.execute_button = ttk.Button(controls, text="승인 항목 실행", command=self.execute)
        for button in (self.approve_button, self.exclude_button, self.edit_button, self.execute_button):
            button.pack(side="left", padx=3)
        ttk.Button(controls, text="거절 / 닫기", command=self.close).pack(side="left", padx=3)
        self.results_box = ttk.LabelFrame(self, text="Target별 실행 결과 · 성공한 작업은 각각 되돌릴 수 있습니다")
        self.results_tree = ttk.Treeview(self.results_box, columns=("target", "status", "journal"),
                                        show="headings", height=3, selectmode="browse")
        for key, label in (("target", "Target"), ("status", "결과"), ("journal", "실행 기록 경로")):
            self.results_tree.heading(key, text=label)
        self.results_tree.column("status", width=90, stretch=False)
        self.results_tree.pack(fill="x")
        self.rollback_button = ttk.Button(self.results_box, text="선택한 성공 작업 되돌리기", command=self.rollback)
        self.rollback_button.pack(anchor="w", pady=3)
        self.results_tree.bind("<<TreeviewSelect>>", lambda event: self.buttons())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self.on_destroy)
        self.poll_id = self.after(100, self.poll)
        self.submit("prepare", review.prepare)

    def buttons(self) -> None:
        valid = not self.busy and not self.review.cancelled.is_set()
        self.send_button.configure(state="normal" if valid and self.stage == "consent" else "disabled")
        reviewing = valid and self.stage == "review" and not self.review.attempted
        positions = self.selection()
        for button in (self.approve_button, self.exclude_button):
            button.configure(state="normal" if reviewing and positions else "disabled")
        self.edit_button.configure(state="normal" if reviewing and len(positions) == 1 else "disabled")
        approved = any(item["approved"] for plan in self.review.plans for item in plan["items"])
        self.execute_button.configure(state="normal" if reviewing and approved and not self.review.execution_error
                                      else "disabled")
        selection = self.results_tree.selection()
        can_undo = (not self.busy and selection and
                    self.review.results[int(selection[0])]["status"] == "COMMITTED")
        self.rollback_button.configure(state="normal" if can_undo else "disabled")
        for entry in self.inputs:
            entry.configure(state="normal" if self.stage == "consent" and not self.busy else "disabled")
        self.mode_box.configure(state="readonly" if self.stage == "consent" and not self.busy else "disabled")

    def submit(self, name: str, operation: Callable[[], object]) -> None:
        if self.busy or self.closed:
            return
        self.busy = True
        self.buttons()
        threading.Thread(target=perform, args=(self.outbox, name, operation), daemon=True, name="japa-review").start()

    def send(self) -> None:
        if self.busy or self.stage != "consent" or self.review.cancelled.is_set():
            return
        endpoint, model = self.endpoint.get().strip(), self.model.get().strip()
        if not endpoint or not model:
            self.status.set("전송할 서버 endpoint와 모델을 입력하세요.")
            return
        action = self.mode.get()
        if action == "move" and not messagebox.askyesno("실제 이동 모드", MOVE_WARNING, parent=self):
            self.mode.set("symlink")
            return
        self.stage = "classifying"
        if self.on_status is not None:
            self.on_status("전송 동의 · 분류 결과 대기")
        self.status.set("동의한 요청을 전송하고 분류 응답을 기다리는 중입니다…")
        self.submit("classify", partial(self.review.classify, endpoint, model, consent=True, action=action))

    def render(self) -> None:
        for tree in (self.before_tree, self.after_tree):
            tree.delete(*tree.get_children())
        self.positions.clear()
        for plan_index, plan in enumerate(self.review.plans):
            source = self.before_tree.insert("", "end", text=plan["source_root"], open=True)
            target = self.after_tree.insert("", "end", text=plan["output_root"], open=True)
            files = {file["file_id"]: file for file in plan["files"]}
            branches = {}
            for item_index, item in enumerate(plan["items"]):
                file = files[item["file_id"]]
                self.insert_path(self.before_tree, source, file["rel_path"], (), branches)
                changed = file["name"] != PurePosixPath(item["target_rel_path"]).name
                label = ("승인" if item["approved"] else "미승인") + (" · 이름 변경" if changed else "")
                node = self.insert_path(self.after_tree, target, item["target_rel_path"], (label,), branches)
                self.positions[node] = plan_index, item_index

    def insert_path(self, tree: ttk.Treeview, parent: str, relative: str, values: tuple,
                    branches: dict) -> str:
        for part in PurePosixPath(relative).parts[:-1]:
            key = (str(tree), parent, part)
            if key not in branches:
                branches[key] = tree.insert(parent, "end", text=part, open=True)
            parent = branches[key]
        return tree.insert(parent, "end", text=PurePosixPath(relative).name, values=values)

    def selection(self) -> list[tuple[int, int]]:
        return [self.positions[node] for node in self.after_tree.selection() if node in self.positions]

    def show_reason(self, event: tk.Event | None = None) -> None:
        positions = self.selection()
        if positions:
            plan, item = positions[0]
            self.reason.set("분류 이유: " + self.review.plans[plan]["items"][item]["reason"])
        else:
            self.reason.set("항목을 선택하면 분류 이유가 표시됩니다.")
        self.buttons()

    def approve(self, approved: bool) -> None:
        if self.busy or self.stage != "review":
            return
        positions = self.selection()
        if not positions:
            self.status.set("오른쪽 트리에서 파일 항목을 선택하세요.")
            return
        try:
            self.review.approve(positions, approved)
            self.render()
            self.buttons()
            count = sum(item["approved"] is True for plan in self.review.plans for item in plan["items"])
            self.status.set(f"승인 {count}개 · 실제 작업은 승인 항목 실행 버튼의 최종 확인 후 수행합니다.")
        except ValueError as error:
            self.status.set(str(error))

    def edit(self) -> None:
        positions = self.selection()
        if self.busy or self.stage != "review" or len(positions) != 1:
            return
        plan, item = positions[0]
        relative = simpledialog.askstring("목적지 수정", "현재 Target 안의 기존 폴더/파일명 (상대 경로)",
                                         initialvalue=self.review.plans[plan]["items"][item]["target_rel_path"], parent=self)
        if relative is not None:
            self.status.set("수정한 목적지를 검증하는 중입니다…")
            self.submit("edit", partial(self.review.edit, plan, item, relative))

    def execute(self) -> None:
        if self.busy or self.stage != "review" or self.review.attempted:
            return
        if self.review.execution_error:
            self.status.set("분류 완료 · 실행 불가: " + self.review.execution_error)
            return
        count = sum(item["approved"] is True for plan in self.review.plans for item in plan["items"])
        if not count:
            self.status.set("실행할 항목을 먼저 승인하세요.")
            return
        moving = self.review.action == "move"
        warning = MOVE_WARNING if moving else "승인한 항목의 심링크를 생성합니다."
        if not messagebox.askyesno("최종 실행 확인", f"{warning}\n승인된 {count}개 항목을 실행할까요?", parent=self):
            return
        directories: dict[str, str] = {}
        for plan in self.review.plans:
            target = Path(plan["output_root"])
            volume = target.anchor.casefold()
            if volume in directories or not any(item["approved"] for item in plan["items"]):
                continue
            directory = filedialog.askdirectory(parent=self, initialdir=str(target),
                title=f"{target.anchor} 드라이브의 실행 기록 폴더 선택 (Source 밖)", mustexist=True)
            if not directory:
                return
            directories[volume] = directory
        self.status.set("승인 항목을 재검증하고 실행하는 중입니다…")
        self.submit("execute", partial(self.review.execute, directories, move_confirmed=moving))

    def sync_results(self, jobs: list[ExecutionResult]) -> None:
        undone = {Path(job["journal_path"]): job for job in jobs if job["status"] == "ROLLED_BACK"}
        changed = False
        for index, result in enumerate(self.review.results):
            job = undone.get(Path(result["journal_path"]))
            if job is not None and result["status"] == "COMMITTED":
                self.review.results[index] = copy.deepcopy(job)
                changed = True
        if changed:
            self.render_results()
            self.buttons()

    def render_results(self) -> None:
        if not self.review.results:
            return
        selected = self.results_tree.selection()
        self.results_tree.delete(*self.results_tree.get_children())
        labels = {"COMMITTED": "성공", "FAILED": "실패", "NOT_STARTED": "미실행", "ROLLED_BACK": "되돌림"}
        for index, result in enumerate(self.review.results):
            self.results_tree.insert("", "end", iid=str(index), values=(result["output_root"],
                                     labels[result["status"]], result["journal_path"]))
        if selected and self.results_tree.exists(selected[0]):
            self.results_tree.selection_set(selected[0])
        self.results_box.pack(fill="x", padx=10, pady=5, before=self.controls)

    def rollback(self) -> None:
        selected = self.results_tree.selection()
        if self.busy or not selected:
            return
        index = int(selected[0])
        result = self.review.results[index]
        if result["status"] != "COMMITTED":
            return
        if messagebox.askyesno("작업 되돌리기", f"이 Target의 성공한 작업을 되돌릴까요?\n{result['output_root']}", parent=self):
            self.status.set("실행 기록과 파일을 확인하고 되돌리는 중입니다…")
            self.submit("rollback", partial(self.review.rollback, index))

    def poll(self) -> None:
        if self.closed:
            return
        try:
            name, result, error = self.outbox.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            if name in ("execute", "rollback"):
                self.render_results()
                if self.on_results is not None and self.review.results:
                    self.on_results(self.review.results)
            if name == "classify" and self.on_status is not None:
                self.on_status("전송 동의 · 분류 실패" if error else "전송·분류 완료")
            if self.review.cancelled.is_set() and name not in ("execute", "rollback"):
                self.stage = "invalid"
                self.status.set("파일·설정 변경 또는 감시 종료로 무효화되었습니다. 다시 검토하세요.")
            elif error is not None:
                self.status.set(("담당 모듈이 아직 구현되지 않았습니다: " if isinstance(error, NotImplementedError)
                                 else "처리 실패: ") + str(error))
                if self.review.attempted:
                    self.stage = "failed"
                    self.status.set(self.status.get() + " Target별 결과와 기록 경로를 확인하세요. 성공한 작업은 유지됩니다.")
                elif name not in ("edit", "execute"):
                    self.stage = "failed"
                self.render()
            elif name == "prepare":
                self.stage = "consent"
                request = self.review.request
                data = {"files": [{key: value for key, value in file.items() if key != "selected"} for file in request["files"]],
                        "targets": request["targets"], "excerpts": []}
                self.payload.configure(state="normal")
                self.payload.insert("1.0", json.dumps(data, ensure_ascii=False, indent=2))
                self.payload.configure(state="disabled")
                self.status.set("서버 주소와 전송 내용을 검토하세요. 동의 전에는 전송하지 않습니다.")
                self.deiconify()
                self.lift()
            elif name in ("classify", "edit"):
                self.stage = "review"
                self.render()
                self.status.set(f"모든 항목은 미승인 상태입니다. 분류 보류 {len(self.review.pending)}개. 목적지를 확인하세요.")
                if self.review.execution_error:
                    self.status.set(self.status.get() + " 실행 불가: " + self.review.execution_error)
            elif name == "execute":
                self.stage = "done"
                self.status.set("실행 결과: " + (", ".join(entry["status"] for entry in result) or "반환된 실행 기록이 없습니다"))
            elif name == "rollback":
                self.status.set("선택한 Target의 작업을 되돌렸습니다. 다른 Target의 작업은 유지됩니다.")
            self.buttons()
        self.poll_id = self.after(100, self.poll)

    def invalidate(self) -> None:
        self.review.cancelled.set()
        self.buttons()
        self.status.set("감시 종료 또는 파일·설정 변경으로 무효화되었습니다.")

    def on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and not self.closed:
            if self.stage == "classifying" and self.on_status is not None:
                self.on_status("전송 동의 · 분류 결과 미확인")
            self.closed = True
            self.review.cancelled.set()
            self.after_cancel(self.poll_id)

    def close(self) -> None:
        if self.busy and self.review.attempted:
            self.status.set("실행 결과를 기다리고 있습니다. 이미 승인한 실행은 강제로 취소하지 않습니다.")
            return
        self.destroy()
