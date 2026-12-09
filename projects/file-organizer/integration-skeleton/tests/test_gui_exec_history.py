"""Role D TDD: gui.py 2단계(on_execute, on_history, resume_interrupted_job, on_rollback) 테스트."""

import unittest
from pathlib import Path
from unittest.mock import patch

import executor
import gui
from models import JournalEntry, Plan


def make_plan(*, action: str = "symlink", approved: bool = True) -> Plan:
    return {
        "source_root": str(Path("src").resolve()),
        "output_root": str(Path("out").resolve()),
        "files": [
            {
                "file_id": "f_0001",
                "rel_path": "보고서.pdf",
                "name": "보고서.pdf",
                "ext": ".pdf",
                "size_bytes": 100,
                "mtime": "2026-11-14T10:30:00Z",
                "selected": True,
            }
        ],
        "items": [
            {
                "plan_id": "p_0001",
                "file_id": "f_0001",
                "action": action,  # type: ignore[typeddict-item]
                "target_rel_path": "문서/보고서.pdf",
                "reason": "규칙 일치",
                "approved": approved,
            }
        ],
    }


def make_entry(status: str = "COMMITTED") -> JournalEntry:
    return {
        "job_id": "job_1",
        "seq_no": 1,
        "plan_id": "p_0001",
        "file_id": "f_0001",
        "src_abs_path": "/tmp/src/보고서.pdf",
        "dst_abs_path": "/tmp/out/문서/보고서.pdf",
        "action": "symlink",
        "status": status,  # type: ignore[typeddict-item]
        "timestamp": "2026-11-14T10:30:00Z",
        "created_dirs": [],
        "message": "충돌 발생" if status == "CONFLICT" else "",
    }


class GuiExecHistoryTests(unittest.TestCase):
    def setUp(self):
        gui.reset_state()

    def test_on_execute_skips_when_no_plan_or_no_approved_items(self):
        with patch("executor.execute_plan") as mock_exec:
            gui.on_execute()
            gui.get_state()["plan"] = make_plan(approved=False)
            gui.on_execute()
        mock_exec.assert_not_called()
        self.assertIn("승인", gui.get_state()["last_notice"])

    def test_on_execute_symlink_checks_permission_and_prevents_duplicate_run(self):
        gui.get_state()["plan"] = make_plan(action="symlink", approved=True)
        gui.configure_options(journal_path="job.jsonl")
        order: list[str] = []
        with patch("safety.check_symlink_permission", side_effect=lambda *a: order.append("perm")), patch(
            "executor.execute_plan",
            side_effect=lambda *a, **kw: order.append("exec") or [make_entry("COMMITTED")],
        ) as mock_exec:
            gui.on_execute()
            # 재호출 시 중복 실행되지 않아야 함
            gui.on_execute()

        self.assertEqual(order, ["perm", "exec"])
        self.assertEqual(mock_exec.call_count, 1)
        self.assertFalse(mock_exec.call_args.kwargs["move_confirmed"])
        self.assertIsNone(gui.get_state()["plan"])
        self.assertEqual(len(gui.get_state()["entries"]), 1)

    def test_on_execute_move_requires_second_warning_confirmation(self):
        warnings: list[str] = []
        gui.configure_options(
            action="move",
            journal_path="job.jsonl",
            confirm_callback=lambda msg: warnings.append(msg) or True,
        )
        gui.get_state()["plan"] = make_plan(action="move", approved=True)

        # 2차 최종 경고 거절 시 실행 안 함 & 계획 유지
        gui.configure_options(action="move", confirm_callback=lambda msg: False)
        with patch("executor.execute_plan") as mock_exec:
            gui.on_execute()
        mock_exec.assert_not_called()
        self.assertIsNotNone(gui.get_state()["plan"])

        # 2차 최종 경고 승인 시 단일 호출에만 move_confirmed=True
        warnings.clear()
        gui.configure_options(action="move", confirm_callback=lambda msg: warnings.append(msg) or True)
        with patch("executor.execute_plan", return_value=[make_entry("COMMITTED")]) as mock_exec:
            gui.on_execute()
        self.assertIn(executor.MOVE_WARNING, warnings[-1])
        self.assertTrue(mock_exec.call_args.kwargs["move_confirmed"])

    def test_on_execute_failure_records_journal_path_and_propagates(self):
        gui.get_state()["plan"] = make_plan(action="symlink", approved=True)
        gui.configure_options(journal_path="job.jsonl")
        journal_abs = str(Path("job.jsonl").resolve())
        for err in (ValueError("새 충돌 발생"), OSError("권한 부족")):
            with self.subTest(err=type(err).__name__):
                gui.get_state()["plan"] = make_plan(action="symlink", approved=True)
                with patch("safety.check_symlink_permission"), patch("executor.execute_plan", side_effect=err):
                    with self.assertRaises(type(err)):
                        gui.on_execute()
                notice = gui.get_state()["last_notice"]
                self.assertIn(journal_abs, notice)
                self.assertIn("TxF", notice)

    def test_on_history_reads_entries_and_flags_pending_jobs(self):
        with self.assertRaises(ValueError):
            gui.on_history()

        gui.configure_options(journal_path="job.jsonl")
        with patch("journal.read_entries", return_value=[make_entry("PENDING")]) as mock_read:
            gui.on_history()
        mock_read.assert_called_once_with(str(Path("job.jsonl").resolve()))
        self.assertEqual(len(gui.get_state()["entries"]), 1)
        self.assertIn("자동 재개하지", gui.get_state()["last_notice"])

    def test_resume_existing_commit_is_read_only_with_unapproved_plan(self):
        plan = make_plan(action="move", approved=False)
        with patch("planner.load_plan", return_value=plan), patch("os.path.lexists", return_value=True), patch(
            "executor.resume_job", return_value=[]
        ) as resume, patch("journal.read_entries", return_value=[make_entry()]), patch("executor.execute_plan") as execute:
            resumed = gui.resume_interrupted_job("plan.json", "job.jsonl")
        resume.assert_called_once_with(plan, str(Path("job.jsonl").resolve()))
        execute.assert_not_called()
        self.assertEqual(len(resumed), 1)
        self.assertFalse(plan["items"][0]["approved"])

    def test_resume_without_commit_reopens_plan_and_requires_item_approval(self):
        plan = make_plan(action="move", approved=False)
        with patch("planner.load_plan", return_value=plan), patch("os.path.lexists", return_value=False), patch(
            "workflow.prepare_review", return_value=plan
        ), patch("safety.check_execution_support"), patch("executor.resume_job") as resume, patch("executor.execute_plan") as execute:
            self.assertEqual(gui.resume_interrupted_job("plan.json", "job.jsonl"), [])
        resume.assert_not_called()
        execute.assert_not_called()
        self.assertFalse(gui.get_state()["plan"]["items"][0]["approved"])
        self.assertIn("다시 검토", gui.get_state()["last_notice"])

    def test_on_rollback_updates_entries_and_highlights_conflict(self):
        with self.assertRaises(ValueError):
            gui.on_rollback()

        gui.configure_options(journal_path="job.jsonl")
        with patch("executor.rollback_job", return_value=[make_entry("CONFLICT")]) as mock_rb:
            gui.on_rollback()
        mock_rb.assert_called_once_with(str(Path("job.jsonl").resolve()))
        self.assertEqual(gui.get_state()["entries"][0]["status"], "CONFLICT")
        self.assertIn("CONFLICT", gui.get_state()["last_notice"])


if __name__ == "__main__":
    unittest.main()
