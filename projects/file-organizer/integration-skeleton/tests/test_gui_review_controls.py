"""실제 수동 GUI에서 보이는 검토 내용과 탐색 조건, 저장·수정 버튼을 확인한다."""

from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import gui
import planner
from test_gui_manual_review import descendants, manual_review


def test_visible_history_and_origin_for_renamed_or_unassigned_files(manual_review):
    root, buttons, after, history, plan = manual_review
    manual = root.children["page"].content.children["manual"]
    _, before, _, _ = [w for w in descendants(manual) if isinstance(w, ttk.Treeview)]
    first, second, pending = plan["files"]
    plan["items"].pop()
    plan["items"][1].update(target_rel_path="sorted/renamed.txt", reason="회의록")
    root.event_generate("<<ExecutionResults>>")
    root.update()

    node = f"item:{plan['items'][1]['plan_id']}"
    assert after.item(node, "values") == (second["rel_path"], "회의록")
    after.selection_set(node)
    root.update()
    assert before.selection() == (f"source:{second['file_id']}",)
    assert before.item(f"source:{pending['file_id']}", "values") == ("분류 보류",)
    assert before.item(f"source:{first['file_id']}", "values") == ("제안 있음",)

    entry = history.insert("", "end", values=("COMMITTED", "example"))
    assert history.bbox(entry)
    for label in ("계획 저장", "이력 리플레이", "저장 계획 재검토 / 완료 확인", "선택 목적지 수정"):
        assert buttons[label].winfo_viewable()


def test_edit_then_save_full_destination_and_reset_approval(manual_review, tmp_path):
    _, buttons, after, _, plan = manual_review
    plan["items"][0]["approved"] = True
    after.selection_set("item:2")
    destination = "custom/second-renamed.txt"
    with patch("gui.simpledialog.askstring", return_value=destination):
        buttons["선택 목적지 수정"].invoke()
    assert after.selection() == ("item:2",)
    assert not any(item["approved"] for item in gui.get_state()["plan"]["items"])

    plan_path = tmp_path / "reviewed.json"
    with patch("gui.filedialog.asksaveasfilename", return_value=str(plan_path)):
        buttons["계획 저장"].invoke()
    assert planner.load_plan(str(plan_path))["items"][1]["target_rel_path"] == destination


def test_scan_options_and_bulk_selection_use_visible_file_list(manual_review):
    _, buttons, _, _, plan = manual_review
    root = Path(plan["source_root"])
    (root / "ignored").mkdir()
    (root / "ignored" / "ignore.txt").touch()
    (root / "skip.png").touch()

    def accept(dialog, window):
        for key, value in dict(modified_from="2000-01-01", modified_to="2099-01-01",
                               extensions="txt", max_depth="3", exclude_dirs="ignored").items():
            dialog.fields[key].insert(0, value)
        dialog.ok()

    with patch.object(gui._ScanOptions, "wait_window", accept):
        buttons["탐색 조건"].invoke()
    assert gui.get_state()["plan"] is None
    assert not gui.get_state()["files"]
    buttons["파일 탐색"].invoke()
    files = gui.get_state()["files"]
    assert {f["name"] for f in files} == {"first.txt", "second.txt", "third.txt"}
    buttons["전체 선택"].invoke()
    assert all(f["selected"] for f in files)
    buttons["전체 해제"].invoke()
    assert not any(f["selected"] for f in files)
