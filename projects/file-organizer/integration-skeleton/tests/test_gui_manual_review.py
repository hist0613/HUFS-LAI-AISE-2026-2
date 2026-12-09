"""수동 GUI에서 다중 승인과 실행 기록을 검증한다."""

import os
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import pytest

import gui
import journal
import safety
import scanner
from models import Plan


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def click_row(tree, item, *, state=0):
    x, y, _, height = tree.bbox(item)
    tree.event_generate("<ButtonPress-1>", x=x + 100, y=y + height // 2, state=state)
    tree.event_generate("<ButtonRelease-1>", x=x + 100, y=y + height // 2, state=state)


@pytest.fixture
def manual_review(tk_root, tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    for name in ("first.txt", "second.txt", "third.txt"):
        (source / name).write_text(name, encoding="utf-8")
    files = scanner.scan_files(str(source))
    for file in files:
        file["selected"] = True
    plan: Plan = {
        "source_root": str(source),
        "output_root": str(target),
        "files": files,
        "items": [
            {
                "plan_id": str(index), "file_id": file["file_id"], "action": "move",
                "target_rel_path": f"sorted/{file['name']}", "reason": "", "approved": False,
            }
            for index, file in enumerate(files, 1)
        ],
    }
    root = tk.Toplevel(tk_root)
    gui.reset_state()
    gui.get_state().update(plan=plan, files=files)
    try:
        with patch("gui.tk.Tk", return_value=root), patch.object(root, "mainloop"), patch(
            "folder_config.load_folder_lists", return_value=None
        ):
            gui.launch(source_root=str(source), output_root=str(target))
            root.update()
        widgets = list(descendants(root.children["manual"]))
        buttons = {w.cget("text"): w for w in widgets if isinstance(w, ttk.Button)
                   and w.cget("text") not in {"폴더 선택", "폴더 미리보기"}}
        _, _, after, history = [w for w in widgets if isinstance(w, ttk.Treeview)]
        yield root, buttons, after, history, plan
    finally:
        root.destroy()
        gui.reset_state()


def test_regular_and_ctrl_clicks_preserve_approvals_and_select_multiple_rows(manual_review):
    _, buttons, after, _, plan = manual_review
    plan["items"][0]["approved"] = True
    with patch("workflow.prepare_review", wraps=gui.workflow.prepare_review) as prepare:
        click_row(after, "item:2")
        click_row(after, "item:3", state=0x0004)
    prepare.assert_not_called()
    assert plan["items"][0]["approved"]
    assert set(after.selection()) == {"item:2", "item:3"}

    buttons["선택 항목 승인"].invoke()
    assert all(item["approved"] for item in plan["items"])
    assert set(after.selection()) == {"item:2", "item:3"}
    buttons["선택 항목 제외"].invoke()
    assert [item["approved"] for item in plan["items"]] == [True, False, False]

    click_row(after, "item:1")
    click_row(after, "item:3", state=0x0001)
    assert set(after.selection()) == {"item:1", "item:2", "item:3"}


def test_drag_to_another_folder_resets_approvals_for_review(manual_review):
    root, _, after, _, plan = manual_review
    plan["items"][0]["approved"] = True
    plan["items"][2]["target_rel_path"] = "other/third.txt"
    root.event_generate("<<ExecutionResults>>")
    root.update()

    start_x, start_y, _, start_height = after.bbox("item:1")
    end_x, end_y, _, end_height = after.bbox("adir:other")
    after.event_generate("<ButtonPress-1>", x=start_x + 100, y=start_y + start_height // 2)
    after.event_generate("<ButtonRelease-1>", x=end_x + 100, y=end_y + end_height // 2)

    prepared = gui.get_state()["plan"]
    assert prepared["items"][0]["target_rel_path"] == "other/first.txt"
    assert not any(item["approved"] for item in prepared["items"])


@pytest.mark.skipif(os.name != "nt", reason="Windows TxF integration")
@pytest.mark.parametrize("target_exists", [True, False])
def test_execute_uses_a_new_journal_each_time_and_can_undo_from_the_history(manual_review, target_exists):
    root, buttons, _, history, plan = manual_review
    try:
        safety.check_execution_support(plan)
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"TxF unavailable: {error}")

    source, target = Path(plan["source_root"]), Path(plan["output_root"])
    if not target_exists:
        target.rmdir()
    for item in plan["items"][:2]:
        item["approved"] = True
    root.event_generate("<<ExecutionResults>>")

    with patch("gui.filedialog.asksaveasfilename", side_effect=AssertionError("Journal save dialog opened")), patch(
        "gui.filedialog.askopenfilename", side_effect=AssertionError("Journal open dialog opened")
    ), patch("gui.messagebox.askyesno", return_value=True):
        buttons["승인 항목 실행"].invoke()
        first = Path(gui.get_state()["jobs"][0]["journal_path"])
        assert first.parent == (target if target_exists else target.parent)
        assert first.suffix == ".jsonl"
        assert len(journal.read_entries(str(first))) == 2
        assert (target / "sorted" / "first.txt").is_file()
        assert (target / "sorted" / "second.txt").is_file()
        assert (source / "third.txt").is_file()

        history.selection_set("job:0")
        buttons["선택 이력 되돌리기"].invoke()
        assert (source / "first.txt").is_file() and (source / "second.txt").is_file()
        assert gui.get_state()["jobs"][0]["status"] == "ROLLED_BACK"

        gui.get_state()["plan"] = plan
        root.event_generate("<<ExecutionResults>>")
        buttons["승인 항목 실행"].invoke()
        second = Path(gui.get_state()["jobs"][1]["journal_path"])
        assert second != first and second.is_file() and first.is_file()
