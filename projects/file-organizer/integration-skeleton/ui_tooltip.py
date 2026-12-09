"""설명은 마우스 호버 또는 키보드 포커스가 있을 때만 표시한다."""

import tkinter as tk
from tkinter import ttk


class Tooltip:
    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.widget, self.text = widget, text
        self.pending: str | None = None
        self.popup: tk.Toplevel | None = None
        for event in ("<Enter>", "<FocusIn>"):
            widget.bind(event, self.schedule, add="+")
        for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Unmap>", "<Destroy>"):
            widget.bind(event, self.hide, add="+")

    def schedule(self, event=None) -> None:
        self.hide()
        self.pending = self.widget.after(450, self.show)

    def show(self) -> None:
        self.pending = None
        if not self.widget.winfo_exists() or not self.widget.winfo_viewable():
            return
        self.popup = tk.Toplevel(self.widget)
        self.popup.withdraw()
        self.popup.overrideredirect(True)
        ttk.Label(self.popup, text=self.text, wraplength=380, padding=8,
                  relief="solid", borderwidth=1).pack()
        self.popup.update_idletasks()
        x = min(self.widget.winfo_rootx(), self.widget.winfo_screenwidth() - self.popup.winfo_reqwidth())
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        if y + self.popup.winfo_reqheight() > self.widget.winfo_screenheight():
            y = self.widget.winfo_rooty() - self.popup.winfo_reqheight() - 4
        self.popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.popup.deiconify()

    def hide(self, event=None) -> None:
        if self.pending is not None:
            self.widget.after_cancel(self.pending)
            self.pending = None
        if self.popup is not None:
            self.popup.destroy()
            self.popup = None
