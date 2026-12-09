"""작은 창과 긴 목록에서 메인 GUI를 스크롤할 수 있는지 확인한다."""

import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

import pytest

import gui
from test_gui_manual_review import manual_review


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


@pytest.fixture(params=[False, True], ids=["live", "demo"])
def screen(tk_root, request):
    root = tk.Toplevel(tk_root)
    gui.reset_state()
    try:
        with patch("gui.tk.Tk", return_value=root), patch.object(root, "mainloop"), patch(
            "folder_config.load_folder_lists", return_value=None
        ):
            gui.launch(demo=request.param)
            root.geometry("850x360")
            root.update()
        yield root
    finally:
        root.destroy()
        gui.reset_state()


def wheel_down(widget):
    if widget.tk.call("tk", "windowingsystem") == "x11":
        widget.event_generate("<Button-5>")
    else:
        widget.event_generate("<MouseWheel>", delta=-120)
    widget.update()


def test_page_wheel_and_scrollbar_reveal_history_in_a_short_window(screen):
    widgets = list(descendants(screen))
    canvas = next((w for w in widgets if isinstance(w, tk.Canvas)), None)
    assert canvas is not None and canvas.yview()[1] < 1
    history = [w for w in widgets if isinstance(w, ttk.Treeview)][-1]
    bottom = canvas.winfo_rooty() + canvas.winfo_height()
    assert history.winfo_rooty() + history.winfo_height() > bottom

    label = next(w for w in widgets if isinstance(w, ttk.Label))
    wheel_down(label)
    assert canvas.yview()[0] > 0

    bar = next(w for w in canvas.master.winfo_children() if isinstance(w, ttk.Scrollbar))
    bar.tk.call(bar.cget("command"), "moveto", 1)
    screen.update()
    assert canvas.yview()[1] == 1
    assert history.winfo_rooty() + history.winfo_height() <= bottom

    content = canvas.master.content
    screen.geometry(f"850x{content.winfo_reqheight() + 60}")
    screen.update()
    assert canvas.yview() == (0.0, 1.0)
    assert content.winfo_height() == canvas.winfo_height()


def test_tree_scrolls_independently_and_continues_the_page_at_its_end(screen):
    widgets = list(descendants(screen))
    trees = [w for w in widgets if isinstance(w, ttk.Treeview)]
    assert len(trees) == 4
    for tree in trees:
        assert any(isinstance(w, ttk.Scrollbar) for w in tree.master.winfo_children())

    canvas = next(w for w in widgets if isinstance(w, tk.Canvas))
    first = trees[0]
    for number in range(25):
        first.insert("", "end", text=f"파일 {number}")
    screen.update()
    wheel_down(first)
    assert first.yview()[0] > 0
    assert canvas.yview()[0] == 0

    first.yview_moveto(1)
    wheel_down(first)
    assert first.yview()[1] == 1
    assert canvas.yview()[0] > 0


def test_bulk_selection_keeps_the_file_list_position(manual_review):
    root, buttons, _, _, plan = manual_review
    files = next(w for w in descendants(root) if isinstance(w, ttk.Treeview))
    gui.get_state()["files"] = [
        {**plan["files"][0], "file_id": str(number), "rel_path": f"file-{number}.txt", "selected": False}
        for number in range(25)
    ]
    root.event_generate("<<ExecutionResults>>")
    root.update()
    files.yview_moveto(0.5)
    top = files.yview()[0]
    assert top > 0

    buttons["전체 선택"].invoke()
    root.update()
    assert files.yview()[0] == top
