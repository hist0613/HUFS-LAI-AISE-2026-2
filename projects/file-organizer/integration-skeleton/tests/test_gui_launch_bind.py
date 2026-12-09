"""Role D TDD: gui.py 3단계(폴더 단위 선택, 드래그앤드랍 경로 이동, Watchdog 자동 실행 진입) 테스트."""

import copy
import inspect
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import gui
import main
from models import Plan, ScannedFile


def make_files() -> list[ScannedFile]:
    return [
        {
            "file_id": "f_0001",
            "rel_path": "문서/보고서.pdf",
            "name": "보고서.pdf",
            "ext": ".pdf",
            "size_bytes": 100,
            "mtime": "2026-12-08T00:00:00Z",
            "selected": False,
        },
        {
            "file_id": "f_0002",
            "rel_path": "문서/메모.txt",
            "name": "메모.txt",
            "ext": ".txt",
            "size_bytes": 50,
            "mtime": "2026-12-08T00:00:00Z",
            "selected": False,
        },
        {
            "file_id": "f_0003",
            "rel_path": "사진/휴가.jpg",
            "name": "휴가.jpg",
            "ext": ".jpg",
            "size_bytes": 200,
            "mtime": "2026-12-08T00:00:00Z",
            "selected": True,
        },
    ]


def make_plan() -> Plan:
    return {
        "source_root": str(Path("src").resolve()),
        "output_root": str(Path("out").resolve()),
        "files": make_files(),
        "items": [
            {
                "plan_id": "p_0001",
                "file_id": "f_0001",
                "action": "symlink",
                "target_rel_path": "문서/보고서.pdf",
                "reason": "분류",
                "approved": True,
            }
        ],
    }


class GuiLaunchBindTests(unittest.TestCase):
    def setUp(self):
        gui.reset_state()

    def test_toggle_folder_selection_toggles_subtree_and_invalidates_plan(self):
        gui.get_state()["files"] = make_files()
        gui.get_state()["plan"] = make_plan()
        self.assertTrue(gui.toggle_folder_selection("문서"))
        self.assertEqual([f["selected"] for f in gui.get_state()["files"]], [True, True, True])
        self.assertIsNone(gui.get_state()["plan"])

        self.assertFalse(gui.toggle_folder_selection("문서"))
        self.assertEqual([f["selected"] for f in gui.get_state()["files"]], [False, False, True])
        with self.assertRaises(ValueError):
            gui.toggle_folder_selection("없는폴더")

    def test_move_item_to_folder_rebuilds_target_path_and_calls_prepare_review(self):
        gui.get_state()["plan"] = make_plan()

        def fake_prepare(candidate: Plan) -> Plan:
            updated = copy.deepcopy(candidate)
            for item in updated["items"]:
                item["approved"] = False
            return updated

        with patch("workflow.prepare_review", side_effect=fake_prepare) as mock_prep:
            moved = gui.move_item_to_folder("p_0001", "업무")
        mock_prep.assert_called_once()
        self.assertEqual(moved["items"][0]["target_rel_path"], "업무/보고서.pdf")
        self.assertFalse(moved["items"][0]["approved"])

        with patch("workflow.prepare_review", side_effect=fake_prepare):
            root_moved = gui.move_item_to_folder("p_0001", ".")
        self.assertEqual(root_moved["items"][0]["target_rel_path"], "보고서.pdf")

    def test_main_gui_forwards_watchdog_source_output_and_auto_scan(self):
        argv = ["main.py", "--gui", "--source", "src", "--output", "out", "--auto-scan"]
        with (
            patch.object(os, "name", "nt"), patch("sys.argv", argv),
            patch("main._ask_admin_restart", return_value=False),
            patch("gui.launch") as mock_launch, patch("app_session.AppSession") as session,
        ):
            session.return_value.acquire.return_value = True
            code = main.main()
        self.assertEqual(code, 0)
        mock_launch.assert_called_once_with(
            background=False, session=session.return_value, source_root="src", output_root="out", auto_scan=True
        )

    def test_admin_restart_releases_session_and_resumes_on_cancel(self):
        for restarted in (True, False):
            with (
                self.subTest(restarted=restarted), patch.object(os, "name", "nt"),
                patch("sys.argv", ["main.py", "--gui"]), patch("gui.launch") as launch,
                patch("app_session.AppSession") as session,
                patch("main._ask_admin_restart", return_value=True) as ask,
                patch("main._restart_as_admin") as restart,
            ):
                def relaunch():
                    session.return_value.close.assert_called_once()
                    return restarted

                restart.side_effect = relaunch
                self.assertEqual(main.main(), 0)
                ask.assert_called_once()
                restart.assert_called_once()
                self.assertEqual(session.return_value.acquire.call_count, 1 if restarted else 2)
                self.assertEqual(launch.call_count, 0 if restarted else 1)

    def test_gui_launch_signature_remains_backward_compatible(self):
        params = inspect.signature(gui.launch).parameters
        self.assertEqual(params["demo"].default, False)
        self.assertEqual(params["source_root"].default, "")
        self.assertEqual(params["output_root"].default, "")
        self.assertEqual(params["auto_scan"].default, False)


if __name__ == "__main__":
    unittest.main()
