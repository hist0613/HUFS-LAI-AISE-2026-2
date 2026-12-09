"""Role D TDD: gui.py 1단계(상태 관리, on_scan, on_preview, 선택·수정·저장·불러오기) 테스트."""

import copy
import unittest
from pathlib import Path
from unittest.mock import patch

import executor
import gui
from models import Plan, ScannedFile


def make_files(*, selected: bool = False) -> list[ScannedFile]:
    return [
        {
            "file_id": "f_0001",
            "rel_path": "보고서.pdf",
            "name": "보고서.pdf",
            "ext": ".pdf",
            "size_bytes": 100,
            "mtime": "2026-11-14T10:30:00Z",
            "selected": selected,
        }
    ]


def make_plan(*, approved: bool = False) -> Plan:
    return {
        "source_root": str(Path("src").resolve()),
        "output_root": str(Path("out").resolve()),
        "files": make_files(selected=True),
        "items": [
            {
                "plan_id": "p_0001",
                "file_id": "f_0001",
                "action": "symlink",
                "target_rel_path": "문서/보고서.pdf",
                "reason": "규칙 일치",
                "approved": approved,
            }
        ],
    }


class GuiScanPreviewTests(unittest.TestCase):
    def setUp(self):
        gui.reset_state()

    def test_on_scan_populates_files_and_clears_previous_plan(self):
        gui.get_state()["plan"] = make_plan()
        gui.configure_options(max_depth=2, exclude_dirs=("tmp",))
        with patch("scanner.scan_files", return_value=make_files()) as mock_scan:
            gui.on_scan("src")
        mock_scan.assert_called_once_with(str(Path("src").resolve()), max_depth=2, exclude_dirs=("tmp",))
        self.assertEqual(len(gui.get_state()["files"]), 1)
        self.assertIsNone(gui.get_state()["plan"])
        with self.assertRaises(ValueError):
            gui.on_scan("   ")

    def test_toggle_file_selection_invalidates_existing_plan(self):
        gui.get_state()["files"] = make_files(selected=False)
        gui.get_state()["plan"] = make_plan()
        self.assertTrue(gui.toggle_file_selection("f_0001"))
        self.assertTrue(gui.get_state()["files"][0]["selected"])
        self.assertIsNone(gui.get_state()["plan"])
        with self.assertRaises(ValueError):
            gui.toggle_file_selection("f_9999")

    def test_on_preview_validates_roots_and_creates_unapproved_plan(self):
        with self.assertRaises(ValueError):
            gui.on_preview("src", "out")

        gui.get_state()["files"] = make_files(selected=True)
        gui.configure_options(allow_excerpts=False, llm_confirm_callback=lambda r: True)
        order: list[str] = []
        req = {"files": make_files(selected=True), "output_dirs": [], "excerpts": []}
        plan = make_plan(approved=False)
        req = {"files": make_files(selected=True), "output_dirs": [], "excerpts": []}
        gui.configure_options(allow_excerpts=False, llm_confirm_callback=lambda r: True)
        with patch("safety.check_execution_support"), patch(
            "safety.validate_roots",
            side_effect=lambda *a: order.append("validate_roots"),
        ), patch(
            "content.build_llm_request",
            side_effect=lambda *a, **kw: order.append("build_llm_request") or req,
        ), patch(
            "workflow.create_plan",
            autospec=True,
            side_effect=lambda *a, **kw: order.append("create_plan") or plan,
        ) as mock_create:
            gui.on_preview("src", "out")

        mock_create.assert_called_once_with(
            str(Path("src").resolve()),
            str(Path("out").resolve()),
            gui.get_state()["files"],
            action="symlink",
            request=req,
            endpoint="",
            model="",
        )
        self.assertEqual(
            order,
            ["validate_roots", "build_llm_request", "create_plan"],
        )
        self.assertEqual(gui.get_state()["plan"], plan)
        self.assertFalse(gui.get_state()["plan"]["items"][0]["approved"])

    def test_on_preview_llm_consent_and_excerpt_boundary(self):
        gui.get_state()["files"] = make_files(selected=True)
        req = {"files": make_files(selected=True), "output_dirs": [], "excerpts": []}

        # 본문 미허용 + 동의 거절 -> extract_excerpts 및 create_plan 미호출
        gui.configure_options(allow_excerpts=False, llm_confirm_callback=lambda r: False)
        with patch("safety.validate_roots"), patch("content.extract_excerpts") as mock_ext, patch(
            "content.build_llm_request", return_value=req
        ) as mock_build, patch("workflow.create_plan") as mock_create:
            gui.on_preview("src", "out")
        mock_ext.assert_not_called()
        self.assertEqual(mock_build.call_args.args[2], [])
        mock_create.assert_not_called()
        self.assertIsNone(gui.get_state()["plan"])

        # 본문 허용 + 동의 승인 -> extract_excerpts -> build_llm_request -> create_plan
        order: list[str] = []
        excerpts = [{"file_id": "f_0001", "text": "본문", "error": None}]
        gui.configure_options(
            allow_excerpts=True,
            allowed_excerpt_ids=["f_0001"],
            max_chars=300,
            llm_confirm_callback=lambda r: True,
        )
        with patch("safety.validate_roots"), patch(
            "content.extract_excerpts", side_effect=lambda *a, **kw: order.append("extract") or excerpts
        ), patch(
            "content.build_llm_request", side_effect=lambda *a, **kw: order.append("build") or req
        ), patch(
            "workflow.create_plan", side_effect=lambda *a, **kw: order.append("create") or make_plan()
        ):
            gui.on_preview("src", "out")
        self.assertEqual(order, ["extract", "build", "create"])

    def test_configure_move_mode_requires_first_warning_confirmation(self):
        warnings: list[str] = []
        gui.configure_options(action="move", confirm_callback=lambda msg: warnings.append(msg) or False)
        self.assertIn(executor.MOVE_WARNING, warnings[0])
        self.assertEqual(gui.get_state()["action"], "symlink")

        gui.configure_options(action="move", confirm_callback=lambda msg: True)
        self.assertEqual(gui.get_state()["action"], "move")

    def test_toggle_item_approval_and_edit_target_revalidates_and_resets_approvals(self):
        gui.get_state()["plan"] = make_plan(approved=False)
        self.assertTrue(gui.toggle_item_approval("p_0001"))
        self.assertTrue(gui.get_state()["plan"]["items"][0]["approved"])

        def fake_prepare(candidate: Plan) -> Plan:
            updated = copy.deepcopy(candidate)
            for item in updated["items"]:
                item["approved"] = False
            return updated

        with patch("workflow.prepare_review", side_effect=fake_prepare) as mock_prep:
            updated = gui.edit_item_target("p_0001", "문서/새이름.pdf")
        mock_prep.assert_called_once()
        self.assertEqual(updated["items"][0]["target_rel_path"], "문서/새이름.pdf")
        self.assertFalse(updated["items"][0]["approved"])

        # 재검증 실패 시 직전 계획 및 승인 유지
        gui.toggle_item_approval("p_0001")
        with patch("workflow.prepare_review", side_effect=ValueError("잘못된 경로")):
            with self.assertRaises(ValueError):
                gui.edit_item_target("p_0001", "../bad.pdf")
        self.assertEqual(gui.get_state()["plan"]["items"][0]["target_rel_path"], "문서/새이름.pdf")
        self.assertTrue(gui.get_state()["plan"]["items"][0]["approved"])

    def test_save_and_load_plan_revalidates_and_resets_approvals(self):
        gui.get_state()["plan"] = make_plan(approved=True)
        with patch("planner.save_plan") as mock_save:
            gui.save_current_plan("plan.json")
        mock_save.assert_called_once_with(gui.get_state()["plan"], str(Path("plan.json").resolve()))

        loaded = make_plan(approved=True)
        with patch("planner.load_plan", return_value=loaded) as mock_load, patch(
            "workflow.prepare_review", return_value=make_plan(approved=False)
        ) as mock_prep:
            result = gui.load_saved_plan("plan.json")
        mock_load.assert_called_once_with(str(Path("plan.json").resolve()))
        mock_prep.assert_called_once_with(loaded)
        self.assertFalse(result["items"][0]["approved"])

    def test_select_all_files_updates_selection_and_invalidates_plan(self):
        gui.get_state()["files"] = [
            *make_files(selected=False),
            {**make_files(selected=True)[0], "file_id": "f_0002", "rel_path": "메모.txt"},
        ]
        gui.get_state()["plan"] = make_plan()
        self.assertEqual(gui.select_all_files(True), 2)
        self.assertTrue(all(f["selected"] for f in gui.get_state()["files"]))
        self.assertIsNone(gui.get_state()["plan"])

        gui.get_state()["plan"] = make_plan()
        self.assertEqual(gui.select_all_files(False), 0)
        self.assertFalse(any(f["selected"] for f in gui.get_state()["files"]))
        self.assertIsNone(gui.get_state()["plan"])

    def test_select_files_by_filter_supports_date_and_query_and_invalidates_plan(self):
        base = make_files(selected=False)[0]
        gui.get_state()["files"] = [
            {**base, "file_id": "f_0001", "rel_path": "문서/Report_1201.pdf", "mtime": "2026-12-01T00:00:00Z"},
            {**base, "file_id": "f_0002", "rel_path": "문서/report_1207.pdf", "mtime": "2026-12-07T09:00:00Z"},
            {**base, "file_id": "f_0003", "rel_path": "사진/pic_1208.jpg", "mtime": "2026-12-08T10:00:00Z"},
        ]
        gui.get_state()["plan"] = make_plan()
        self.assertEqual(gui.select_files_by_filter(since_mtime="2026-12-06"), 2)
        self.assertEqual([f["selected"] for f in gui.get_state()["files"]], [False, True, True])
        self.assertIsNone(gui.get_state()["plan"])

        self.assertEqual(gui.select_files_by_filter(since_mtime="2026-12-06", query="REPORT"), 1)
        self.assertEqual([f["selected"] for f in gui.get_state()["files"]], [False, True, False])


if __name__ == "__main__":
    unittest.main()
