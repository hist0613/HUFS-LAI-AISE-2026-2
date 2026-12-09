"""수동 복수 Source/Target의 선택 격리와 실제 실행·원복 연결."""

import json
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

import pytest

import gui
from background_ui import BackgroundUI
from auto_review import AutoReview
from manual_batch import ManualBatchWindow, scan_sources
from test_gui_modes import control, pump


@pytest.fixture
def folders(tmp_path):
    sources = [tmp_path / "source1", tmp_path / "source2"]
    targets = [tmp_path / "target1", tmp_path / "target2"]
    for path in sources + targets:
        path.mkdir()
    for source in sources:
        for name in ("same.txt", "second.txt", "skip.pdf"):
            (source / name).write_text(source.name + name, encoding="utf-8")
    return list(map(str, sources)), list(map(str, targets))


@pytest.fixture
def window(tk_root, folders):
    sources, targets = folders
    gui.reset_state()
    window = ManualBatchWindow(tk_root, sources, targets, options={"extensions": ("txt",)},
                               on_results=gui.record_execution_results)
    window.withdraw()
    window.scan()
    pump(tk_root, lambda: not window.busy)
    yield window
    window.destroy()
    gui.reset_state()


def test_scan_keeps_same_ids_separate_and_applies_filters(folders):
    sources, targets = folders
    with patch("classifier._call_llm") as api, patch("executor.execute_plan") as execute:
        notices = scan_sources(sources, targets, {"extensions": ("txt",)})
    assert len(notices) == 4
    assert len({notice.file["file_id"] for notice in notices}) == 2
    assert len({(notice.source_root, notice.file["file_id"]) for notice in notices}) == 4
    assert not any(notice.file["selected"] for notice in notices)
    api.assert_not_called()
    execute.assert_not_called()
    with pytest.raises(ValueError):
        scan_sources(sources + [sources[0]], targets, {})
    with pytest.raises(ValueError):
        scan_sources(sources, [sources[1]], {})


def test_review_rejects_changed_file_before_transmission(folders):
    sources, targets = folders
    notice = scan_sources(sources, targets, {})[0]
    notice.file["selected"] = True
    review = AutoReview([notice], targets, source_roots=sources)
    (Path(notice.source_root) / notice.rel_path).write_text("changed since scan")
    with patch("classifier._call_llm") as api, pytest.raises(ValueError, match="변경"):
        review.prepare()
    api.assert_not_called()


def test_select_review_next_source_and_edit_folders(window, tk_root):
    window.select_all(True)
    with patch("manual_batch.ReviewWindow") as dialog:
        window.open_review()
        first = dialog.call_args.args[1]
        assert len(first.notices) == 2 and all(n.file["selected"] for n in first.notices)
        assert first.outputs == list(window.boxes[1].get(0, "end"))
        assert len(first.source_roots) == 2
        window.select_all(False)  # 열린 검토의 선택은 변경할 수 없다.
        assert sum(n.file["selected"] for n in window.notices.values()) == 2
        dialog.return_value.winfo_exists.return_value = False
        window.open_review()
        second = dialog.call_args.args[1]
        assert first.source_root != second.source_root
        assert [n.file["file_id"] for n in first.notices] == [n.file["file_id"] for n in second.notices]
    window.review_window = None
    window.set_controls()
    window.boxes[0].selection_set(0)
    window.remove_folders(window.boxes[0])
    assert window.boxes[0].size() == 1 and not window.notices


def test_multiple_targets_move_and_rollback_reach_main_history(window, tk_root, tmp_path):
    window.select_all(True)
    window.open_review()
    dialog = window.review_window
    pump(tk_root, lambda: not dialog.busy)
    assert dialog.stage == "consent"
    review = dialog.review
    rows = [{"file_id": notice.file["file_id"], "target_id": f"t_{index:04d}",
             "target_rel_path": notice.rel_path, "reason": "test"}
            for index, notice in enumerate(review.notices, 1)]
    dialog.mode.set("move")
    with patch("classifier._call_llm", return_value=json.dumps(rows)), patch("auto_preview.messagebox.askyesno", return_value=True):
        dialog.send()
        pump(tk_root, lambda: not dialog.busy)
    assert len(review.plans) == 2 and dialog.stage == "review"
    assert not any(item["approved"] for plan in review.plans for item in plan["items"])
    if review.execution_error:
        pytest.skip(review.execution_error)
    review.approve([(0, 0), (1, 0)], True)
    with patch("auto_preview.messagebox.askyesno", return_value=True), patch(
        "auto_preview.filedialog.askdirectory", return_value=str(tmp_path)
    ):
        dialog.execute()
        pump(tk_root, lambda: not dialog.busy)
    assert [job["status"] for job in gui.get_state()["jobs"]] == ["COMMITTED", "COMMITTED"]
    for plan in review.plans:
        relative = plan["files"][0]["rel_path"]
        assert not (Path(plan["source_root"]) / relative).exists()
        assert (Path(plan["output_root"]) / relative).is_file()
    # 두 번째 Source도 같은 file_id/파일명을 사용하지만 별도 계획으로 연결된다.
    second = next(n for n in window.notices.values()
                  if n.source_root != review.source_root and n.rel_path == "same.txt")
    next_review = AutoReview([second], review.outputs, source_roots=review.source_roots)
    next_review.prepare()
    with patch("classifier._call_llm", return_value=json.dumps([
        dict(file_id=second.file["file_id"], target_id="t_0001", target_rel_path="same.txt", reason="test")
    ])):
        next_review.classify("", "", consent=True, action="move")
    assert next_review.plans[0]["items"][0]["target_rel_path"] == "same (1).txt"
    next_review.approve([(0, 0)], True)
    next_review.execute(str(tmp_path), move_confirmed=True)
    assert (Path(review.outputs[0]) / "same.txt").is_file()
    assert (Path(review.outputs[0]) / "same (1).txt").is_file()
    next_review.rollback(0)
    dialog.results_tree.selection_set("0")
    with patch("auto_preview.messagebox.askyesno", return_value=True):
        dialog.rollback()
        pump(tk_root, lambda: not dialog.busy)
    assert [job["status"] for job in gui.get_state()["jobs"]] == ["ROLLED_BACK", "COMMITTED"]
    first = review.plans[0]
    assert (Path(first["source_root"]) / first["files"][0]["rel_path"]).is_file()


def test_quit_waits_for_manual_review_and_preflight_cannot_close(window, tk_root):
    window.select_all(True)
    window.open_review()
    dialog = window.review_window
    pump(tk_root, lambda: not dialog.busy)
    dialog.stage, dialog.busy = "review", True
    dialog.close()
    assert dialog.winfo_exists() and not dialog.review.attempted
    root = tk.Toplevel(tk_root)
    ui = BackgroundUI(root, None, lambda: None, manual_busy=lambda: dialog.busy)
    try:
        ui.quit()
        root.after_cancel(ui.poll_id)
        ui.poll()
        assert root.winfo_exists()
        dialog.busy = False
        pump(tk_root, lambda: not root.winfo_exists())
    finally:
        dialog.busy = False
        if root.winfo_exists():
            root.destroy()


def test_main_entry_uses_manual_roots_and_reuses_window(tk_root, folders):
    sources, targets = folders
    root = tk.Toplevel(tk_root)
    try:
        with patch("gui.tk.Tk", return_value=root), patch.object(root, "mainloop"), patch(
            "folder_config.load_folder_lists", return_value={"source_roots": sources[1:], "output_roots": targets[1:]}
        ), patch("gui.ManualBatchWindow") as dialog:
            gui.launch(source_root=sources[0], output_root=targets[0])
            root.update()
            button = control(root, "여러 폴더 정리 (Source / Target)")
            button.invoke()
            button.invoke()
            dialog.assert_called_once()
            assert dialog.call_args.args[1:3] == ([sources[0]], [targets[0]])
            dialog.return_value.lift.assert_called_once()
    finally:
        root.destroy()
