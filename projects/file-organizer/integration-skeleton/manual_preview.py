"""수동 정리의 전송 내용과 서버를 확인하고 분류 결과를 메인 창에 전달한다."""

import json
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import classifier
import content
import safety
import workflow
from auto_preview import perform
from models import Action, LLMRequest, Plan, ScannedFile


@dataclass
class ManualSelection:
    source: str
    target: str
    files: list[ScannedFile]
    action: Action
    allow_excerpts: bool
    allowed_ids: list[str] | None
    max_chars: int

    def prepare(self) -> LLMRequest:
        safety.validate_roots(self.source, self.target)
        excerpts = []
        if self.allow_excerpts:
            ids = self.allowed_ids
            if ids is None:
                ids = [file["file_id"] for file in self.files if file["selected"]]
            excerpts = content.extract_excerpts(self.source, self.files, allowed_ids=ids, max_chars=self.max_chars)
        return content.build_llm_request(self.files, self.target, excerpts)

    def classify(self, request: LLMRequest, endpoint: str, model: str) -> Plan:
        return workflow.create_plan(self.source, self.target, self.files, request=request,
                                    action=self.action, endpoint=endpoint, model=model)

    def prepare_display(self) -> tuple[LLMRequest, str]:
        request = self.prepare()
        return request, json.dumps(classifier.request_data(request), ensure_ascii=False, indent=2)


class ManualPreviewWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, selection: ManualSelection, endpoint: str, model: str, *,
                 is_current: Callable[[], bool], on_settings: Callable[[str, str], None],
                 on_plan: Callable[[Plan], None]) -> None:
        super().__init__(parent)
        self.title("수동 정리 · LLM 전송 내용 확인")
        self.geometry("720x510")
        self.transient(parent)
        self.selection = selection
        self.is_current, self.on_settings, self.on_plan = is_current, on_settings, on_plan
        self.request: LLMRequest | None = None
        self.outbox = queue.Queue()
        self.busy = False
        self.poll_id: str | None = None
        self.endpoint = tk.StringVar(self, value=endpoint)
        self.model = tk.StringVar(self, value=model)
        self.status = tk.StringVar(self, value="선택한 파일과 Target 폴더 구조를 확인하는 중입니다.")
        self.inputs = []
        for row, (label, variable) in enumerate((("LLM 서버 주소 (endpoint)", self.endpoint), ("모델", self.model))):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", padx=10, pady=4)
            entry = ttk.Entry(self, textvariable=variable, state="readonly")
            entry.grid(row=row, column=1, sticky="ew", padx=10, pady=4)
            self.inputs.append(entry)
        ttk.Label(self, text="서버에 전송할 파일 정보와 Target 하위 폴더").grid(
            row=2, column=0, columnspan=2, sticky="w", padx=10, pady=4)
        self.payload = ScrolledText(self, height=10, wrap="word", state="disabled")
        self.payload.grid(row=3, column=0, columnspan=2, sticky="nsew", padx=10)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(3, weight=1)
        ttk.Label(self, textvariable=self.status, wraplength=680).grid(
            row=4, column=0, columnspan=2, sticky="w", padx=10, pady=6)
        actions = ttk.Frame(self)
        actions.grid(row=5, column=0, columnspan=2, sticky="e", padx=10, pady=6)
        ttk.Button(actions, text="닫기", command=self.destroy).pack(side="right")
        self.send_button = ttk.Button(actions, text="위 내용을 이 서버에 전송하고 분류",
                                      command=self.send, state="disabled")
        self.send_button.pack(side="right", padx=6)
        self.bind("<Destroy>", self._on_destroy)
        self.submit("prepare", selection.prepare_display)

    def submit(self, name: str, operation: Callable[[], object]) -> None:
        self.busy = True
        threading.Thread(target=perform, args=(self.outbox, name, operation),
                         name="japa-manual-preview", daemon=True).start()
        self.poll_id = self.after(50, self.poll)

    def send(self) -> None:
        if not self.is_current():
            self.destroy()
            return
        if self.busy or self.request is None:
            return
        endpoint, model = self.endpoint.get().strip(), self.model.get().strip()
        if not endpoint or not model:
            self.status.set("메인 화면의 LLM 연결 설정을 저장한 뒤 검토 창을 다시 여세요.")
            return
        self.on_settings(endpoint, model)
        self.status.set("동의한 요청을 전송하고 분류 응답을 기다리는 중입니다.")
        self.send_button.state(["disabled"])
        for entry in self.inputs:
            entry.state(["disabled"])
        self.submit("classify", partial(self.selection.classify, self.request, endpoint, model))

    def poll(self) -> None:
        self.poll_id = None
        if not self.is_current():
            self.destroy()
            return
        try:
            name, result, error = self.outbox.get_nowait()
        except queue.Empty:
            self.poll_id = self.after(50, self.poll)
            return
        self.busy = False
        if error is not None:
            self.status.set(f"처리 실패 · {error}")
            if name == "classify":
                self.send_button.state(["!disabled"])
                for entry in self.inputs:
                    entry.state(["!disabled"])
        elif name == "prepare":
            self.request, payload = result
            self.payload.configure(state="normal")
            self.payload.insert("1.0", payload)
            self.payload.configure(state="disabled")
            self.status.set("서버 주소, 모델, 전송 내용을 확인한 뒤 분류하세요.")
            self.send_button.state(["!disabled"])
        else:
            self.on_plan(result)
            self.destroy()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self.poll_id is not None:
            self.after_cancel(self.poll_id)
