"""분류와 실행 환경 분리, 실제 Target별 커밋·실패·복구 연결을 검증한다."""

import copy
import json
import os
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import executor
import gui
import journal
import planner
import safety
import txf
from auto_review import AutoReview
from scanner import inspect_event_file
from watch_monitor import WatchNotice, fingerprint


class ExecutionConnectionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.targets = [self.root / f"target-{i}" for i in range(3)]
        self.notices, self.rows = [], []
        for index, target in enumerate(self.targets):
            target.mkdir()
            path = self.source / f"file-{index}.txt"
            path.write_text(f"original-{index}")
            file, metadata = inspect_event_file(str(self.source), str(path))
            file.update(file_id=f"f_{index}", selected=True)
            self.notices.append(WatchNotice("ready", str(self.source), path.name, file, signature=fingerprint(metadata)))
            self.rows.append(dict(file_id=file["file_id"], target_id=f"t_{index+1:04d}",
                                  target_rel_path=path.name, reason="synthetic response"))
        self.review = AutoReview(self.notices, [str(p) for p in self.targets])

    def classify(self):
        self.review.prepare()
        with patch("classifier._call_llm", return_value=json.dumps(self.rows)) as call:
            self.review.classify("https://test.invalid/v1/chat/completions", "test", consent=True, action="move")
        call.assert_called_once()

    def require_txf(self):
        if os.name != "nt":
            self.skipTest("Windows TxF integration")
        try:
            txf.require_windows()
            txf.check_volume(self.root)
        except (RuntimeError, ValueError) as error:
            self.skipTest(str(error))

    def test_missing_execution_dependency_does_not_block_classification(self):
        with patch("txf.require_windows", side_effect=RuntimeError("pywin32 unavailable")):
            self.classify()
        self.assertEqual(len(self.review.plans), 3)
        self.assertIn("pywin32", self.review.execution_error)
        self.assertTrue(all(not item["approved"] for plan in self.review.plans for item in plan["items"]))
        self.assertEqual(len(list(self.source.iterdir())), 3)
        self.assertTrue(all(not list(target.iterdir()) for target in self.targets))

    def test_path_safety_still_blocks_overlapping_roots_without_txf(self):
        with patch("txf.require_windows", side_effect=AssertionError("must not need TxF")):
            with self.assertRaises(ValueError):
                safety.validate_roots(str(self.source), str(self.source / "inside"))

    def test_all_targets_are_preflighted_before_first_execution(self):
        self.classify()
        self.review.approve([(i, 0) for i in range(3)], True)
        with patch("executor.validate_execution", side_effect=[None, ValueError("bad journal volume")]), patch(
            "executor.execute_plan"
        ) as execute:
            with self.assertRaisesRegex(ValueError, "bad journal"):
                self.review.execute(str(self.root), move_confirmed=True)
        execute.assert_not_called()
        self.assertFalse(self.review.attempted)
        self.assertEqual(len(list(self.source.iterdir())), 3)

    def test_second_target_failure_keeps_first_commit_and_undo_path(self):
        self.require_txf()
        self.classify()
        self.review.approve([(i, 0) for i in range(3)], True)
        # 두 번째 파일에 삭제/이동 공유를 허용하지 않는 실제 Windows 핸들을 유지한다.
        with closing(txf.fs.CreateFileW(str(self.source / "file-1.txt"), txf.fs.GENERIC_READ, 1, None, 3, 0, None)):
            with self.assertRaises(OSError):
                self.review.execute(str(self.root), move_confirmed=True)
        self.assertEqual([row["status"] for row in self.review.results], ["COMMITTED", "FAILED", "NOT_STARTED"])
        first = self.review.results[0]
        self.assertTrue(Path(first["journal_path"]).is_file())
        self.assertEqual(len(journal.read_entries(first["journal_path"])), 1)
        self.assertEqual((self.targets[0] / "file-0.txt").read_text(), "original-0")
        self.assertTrue((self.source / "file-1.txt").is_file())
        self.assertTrue((self.source / "file-2.txt").is_file())
        self.assertTrue(all(not Path(row["journal_path"]).exists() for row in self.review.results[1:]))
        gui.reset_state()
        gui.record_execution_results(self.review.results)
        self.review.rollback(0)
        gui.record_execution_results(self.review.results)
        self.assertEqual(gui.get_state()["jobs"][0]["status"], "ROLLED_BACK")
        self.assertEqual((self.source / "file-0.txt").read_text(), "original-0")
        self.assertFalse((self.targets[0] / "file-0.txt").exists())
        with self.assertRaises(ValueError):
            self.review.execute(str(self.root), move_confirmed=True)

    def test_saved_unapproved_plan_recognizes_committed_subset_without_reexecution(self):
        self.require_txf()
        self.classify()
        plan = copy.deepcopy(self.review.plans[0])
        plan["items"][0]["approved"] = True
        saved = self.root / "plan.json"
        log = self.root / "job.jsonl"
        planner.save_plan(plan, str(saved))
        executor.execute_plan(plan, str(log), move_confirmed=True)
        loaded = planner.load_plan(str(saved))
        self.assertFalse(loaded["items"][0]["approved"])
        with patch("executor.execute_plan", side_effect=AssertionError("must not execute")):
            self.assertEqual(executor.resume_job(loaded, str(log)), [])
        executor.rollback_job(str(log))
        with self.assertRaisesRegex(ValueError, "되돌린"):
            executor.resume_job(loaded, str(log))

    def test_missing_commit_cannot_execute_an_unapproved_loaded_plan(self):
        self.classify()
        with patch("executor.execute_plan") as execute:
            with self.assertRaisesRegex(ValueError, "다시 검토"):
                executor.resume_job(self.review.plans[0], str(self.root / "missing.jsonl"))
        execute.assert_not_called()

    def test_failed_rollback_preserves_success_record_for_another_attempt(self):
        self.review.results = [dict(output_root=str(self.targets[0]), journal_path=str(self.root / "job.jsonl"),
                                    job_id="job", status="COMMITTED", entries=[], message="")]
        with patch("executor.rollback_job", side_effect=ValueError("external file changed")):
            with self.assertRaises(ValueError):
                self.review.rollback(0)
        self.assertEqual(self.review.results[0]["status"], "COMMITTED")
        self.assertIn("external", self.review.results[0]["message"])
