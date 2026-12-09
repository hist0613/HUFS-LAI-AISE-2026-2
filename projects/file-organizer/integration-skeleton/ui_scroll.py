"""메인 화면과 그 안의 파일 목록에 세로 스크롤을 제공한다."""

import tkinter as tk
from tkinter import ttk
from typing import Any


class ScrollPage(ttk.Frame):
    def __init__(self, parent: tk.Misc, *, name: str) -> None:
        super().__init__(parent, name=name)
        background = ttk.Style(self).lookup("TFrame", "background") or parent.cget("background")
        self.canvas = tk.Canvas(self, borderwidth=0, highlightthickness=0, background=background,
                                yscrollincrement=24)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.frame = ttk.Frame(self.canvas)
        self.frame.columnconfigure(0, weight=1)
        self.content = ttk.Frame(self.frame)
        self.content.grid(row=0, column=0, sticky="nsew")
        self.window = self.canvas.create_window(0, 0, window=self.frame, anchor="nw")
        self.frame.bind("<Configure>", self._update_region)
        self.canvas.bind("<Configure>", self._fit_viewport)
        self.window_system = self.tk.call("tk", "windowingsystem")

    def _fit_viewport(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self.window, width=event.width)
        self.frame.rowconfigure(0, minsize=event.height)
        self._update_region(event)

    def _update_region(self, _event: tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox(self.window))

    def bind_wheel(self) -> None:
        """메인 화면의 위젯만 연결해 별도 대화상자에서는 기본 스크롤을 사용한다."""
        widgets: list[tk.Misc] = [self]
        while widgets:
            widget = widgets.pop()
            if isinstance(widget, tk.Toplevel):
                continue
            widget.bind("<MouseWheel>", self._wheel, add="+")
            if self.window_system == "x11":
                widget.bind("<Button-4>", self._wheel, add="+")
                widget.bind("<Button-5>", self._wheel, add="+")
            widgets.extend(widget.winfo_children())

    def _wheel(self, event: tk.Event) -> str | None:
        if event.num in (4, 5):
            steps = -1 if event.num == 4 else 1
        elif event.delta:
            unit = 1 if self.window_system == "aqua" else 120
            steps = max(1, abs(event.delta) // unit)
            if event.delta > 0:
                steps = -steps
        else:
            return None

        widget = event.widget
        if isinstance(widget, ttk.Treeview):
            top, bottom = widget.yview()
            if (steps < 0 and top > 0) or (steps > 0 and bottom < 1):
                widget.yview_scroll(steps, "units")
                return "break"
        self.canvas.yview_scroll(steps, "units")
        return "break"


class ScrolledTree(ttk.Frame):
    def __init__(self, parent: tk.Misc, **options: Any) -> None:
        super().__init__(parent)
        self.tree = ttk.Treeview(self, **options)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
