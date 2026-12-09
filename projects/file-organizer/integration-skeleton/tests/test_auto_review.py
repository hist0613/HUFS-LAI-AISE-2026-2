"""자동 검토 상태와 실행 위임 검증. 안전/실행 담당 모듈과 API는 Mock으로 대체한다."""

import json
import os
import string
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from auto_review import AutoReview
from scanner import inspect_event_file
from watch_monitor import WatchNotice, fingerprint


class AutoReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source, self.target, self.second = self.root / "source", self.root / "target", self.root / "second"
        for path in (self.source, self.target / "docs", self.second / "docs"):
            path.mkdir(parents=True)
        self.notices = []
        for index, name in enumerate(("a.pdf", "b.pdf"), 1):
            path = self.source / name
            path.write_bytes(b"original")
            file, metadata = inspect_event_file(str(self.source), str(path))
            file.update(file_id=f"f_{index}", selected=True)
            self.notices.append(WatchNotice("ready", str(self.source), name, file, signature=fingerprint(metadata)))
        self.review = AutoReview(self.notices, [str(self.target), str(self.second)])
        self.rows = [{"file_id": f"f_{index}", "target_id": f"t_{index:04d}",
                      "target_rel_path": f"docs/{name}", "reason": "자료"}
                     for index, name in enumerate(("a.pdf", "b.pdf"), 1)]
        self.mocks = {}
        for name in ("safety.validate_roots", "safety.validate_plan", "safety.check_execution_support",
                     "safety.check_symlink_permission", "executor.validate_execution", "executor.execute_plan"):
            patcher = patch(name)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        self.mocks["executor.execute_plan"].return_value = [{"status": "COMMITTED"}]

    def classify(self, action="symlink"):
        self.review.prepare()
        with patch("classifier._call_llm", return_value=json.dumps(self.rows)) as api:
            self.review.classify("https://llm.invalid/v1/chat/completions", "test", consent=True, action=action)
        return api

    def test_prepare_never_calls_server_and_consent_is_required(self):
        with patch("classifier._call_llm") as api:
            self.review.prepare()
            self.assertEqual(self.review.request["excerpts"], [])
            self.assertNotIn(str(self.root), json.dumps(self.review.request))
            with self.assertRaises(ValueError):
                self.review.classify("endpoint", "model", consent=False)
            api.assert_not_called()
        self.mocks["executor.execute_plan"].assert_not_called()

    def test_unapproved_items_cannot_execute_and_approved_subset_is_forwarded(self):
        api = self.classify()
        api.assert_called_once()
        self.assertTrue(all(not item["approved"] for plan in self.review.plans for item in plan["items"]))
        with self.assertRaises(ValueError):
            self.review.execute(str(self.root))
        self.review.approve([(0, 0)], True)
        self.review.execute(str(self.root))
        execute = self.mocks["executor.execute_plan"]
        execute.assert_called_once()
        sent = execute.call_args.args[0]
        self.assertEqual([item["file_id"] for item in sent["items"]], ["f_1"])
        self.assertEqual([file["file_id"] for file in sent["files"]], ["f_1"])
        self.assertTrue(sent["items"][0]["approved"])
        self.assertEqual((self.source / "b.pdf").read_bytes(), b"original")
        with self.assertRaises(ValueError):
            self.review.execute(str(self.root))
        execute.assert_called_once()

    def test_cancel_blocks_transmission_and_execution(self):
        self.review.prepare()
        self.review.cancelled.set()
        with patch("classifier._call_llm") as api, self.assertRaises(ValueError):
            self.review.classify("endpoint", "model", consent=True)
        api.assert_not_called()
        with self.assertRaises(ValueError):
            self.review.execute(str(self.root))
        self.mocks["executor.execute_plan"].assert_not_called()

    def test_edit_revalidates_collision_and_resets_all_approvals(self):
        self.classify()
        self.review.approve([(0, 0), (1, 0)], True)
        (self.target / "docs" / "renamed.pdf").touch()
        self.review.edit(0, 0, "docs/renamed.pdf")
        self.assertEqual(self.review.plans[0]["items"][0]["target_rel_path"], "docs/renamed (1).pdf")
        self.assertTrue(all(not item["approved"] for plan in self.review.plans for item in plan["items"]))
        for path in ("../escape.pdf", "new-folder/a.pdf", "/absolute.pdf"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.review.edit(0, 0, path)
        self.mocks["executor.execute_plan"].assert_not_called()

    def test_new_collision_before_execution_requires_reapproval(self):
        self.classify()
        self.review.approve([(0, 0)], True)
        (self.target / "docs" / "a.pdf").touch()
        with self.assertRaisesRegex(ValueError, "다시 승인"):
            self.review.execute(str(self.root))
        self.assertFalse(self.review.plans[0]["items"][0]["approved"])
        self.assertEqual(self.review.plans[0]["items"][0]["target_rel_path"], "docs/a (1).pdf")
        self.mocks["executor.execute_plan"].assert_not_called()

    def test_file_change_before_or_during_request_invalidates_review(self):
        self.review.prepare()
        (self.source / "a.pdf").write_bytes(b"changed file")
        with patch("classifier._call_llm") as api, self.assertRaises(ValueError):
            self.review.classify("endpoint", "model", consent=True)
        api.assert_not_called()
        self.assertTrue(self.review.cancelled.is_set())

    def test_change_while_llm_is_running_discards_returned_plan(self):
        self.review.prepare()
        def answer(*args, **kwargs):
            (self.source / "a.pdf").unlink()
            return json.dumps(self.rows)
        with patch("classifier._call_llm", side_effect=answer), self.assertRaises(ValueError):
            self.review.classify("endpoint", "model", consent=True)
        self.assertEqual(self.review.plans, [])
        self.assertTrue(self.review.cancelled.is_set())

    def test_move_requires_final_confirmation_and_handles_multiple_plans(self):
        self.classify("move")
        self.review.approve([(0, 0), (1, 0)], True)
        with self.assertRaises(ValueError):
            self.review.execute(str(self.root))
        # 승인된 임시 파일 이동을 흉내 내어 다음 Plan이 이미 처리한 Source를 재검사하지 않는지 확인.
        def execute(plan, journal_path, **kwargs):
            for file in plan["files"]:
                item = next(item for item in plan["items"] if item["file_id"] == file["file_id"])
                (Path(plan["source_root"]) / file["rel_path"]).rename(Path(plan["output_root"]) / item["target_rel_path"])
            return [{"status": "COMMITTED"}]
        self.mocks["executor.execute_plan"].side_effect = execute
        entries = self.review.execute(str(self.root), move_confirmed=True)
        self.assertEqual(len(entries), 2)
        self.assertEqual(self.mocks["executor.execute_plan"].call_count, 2)
        self.assertTrue((self.second / "docs/b.pdf").exists())

    def test_partial_execution_failure_cannot_be_retried(self):
        self.classify()
        self.review.approve([(0, 0)], True)
        execute = self.mocks["executor.execute_plan"]
        execute.side_effect = OSError("partial failure")
        with self.assertRaises(OSError):
            self.review.execute(str(self.root))
        with self.assertRaises(ValueError):
            self.review.execute(str(self.root))
        execute.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows 복수 드라이브 경로")
    def test_each_approved_target_uses_a_journal_on_its_volume(self):
        other = next((Path(f"{letter}:/") for letter in string.ascii_uppercase
                      if f"{letter}:" != self.root.drive.upper() and Path(f"{letter}:/").is_dir()), None)
        if other is None:
            self.skipTest("두 번째 드라이브가 필요합니다")
        self.classify()
        self.review.plans[1]["output_root"] = str(other)
        self.review.approve([(0, 0), (1, 0)], True)
        directories = {self.root.anchor.casefold(): str(self.root), other.anchor.casefold(): str(other)}
        with patch("workflow.prepare_review", side_effect=lambda plan: plan):
            with self.assertRaises(ValueError):
                self.review.execute(str(self.root))
            self.mocks["executor.execute_plan"].assert_not_called()
            self.review.execute(directories)
        paths = [Path(call.args[1]).parent for call in self.mocks["executor.execute_plan"].call_args_list]
        self.assertEqual(paths, [self.root, other])

    def test_missing_safety_implementation_is_not_bypassed(self):
        self.review.prepare()
        self.mocks["safety.validate_roots"].side_effect = NotImplementedError("safety")
        with patch("classifier._call_llm") as api, self.assertRaises(NotImplementedError):
            self.review.classify("endpoint", "model", consent=True)
        api.assert_not_called()

    def test_api_failure_and_duplicate_submission_are_reported(self):
        self.review.prepare()
        with patch("classifier._call_llm", side_effect=RuntimeError("timeout")) as api:
            with self.assertRaises(RuntimeError):
                self.review.classify("endpoint", "model", consent=True)
            with self.assertRaises(ValueError):
                self.review.classify("endpoint", "model", consent=True)
        api.assert_called_once()
        self.assertEqual(self.review.plans, [])

    def test_journal_cannot_be_written_inside_another_source(self):
        other_source = self.root / "kakao"
        other_source.mkdir()
        self.review.source_roots.append(str(other_source))
        self.classify()
        self.review.approve([(0, 0)], True)
        with self.assertRaises(ValueError):
            self.review.execute(str(other_source))
        self.mocks["executor.execute_plan"].assert_not_called()

    def test_cancellation_during_request_revalidation_blocks_network(self):
        import target_request
        original = target_request.build_target_request
        self.review.prepare()
        def rebuild(*args, **kwargs):
            result = original(*args, **kwargs)
            self.review.cancelled.set()
            return result
        with patch("workflow.target_request.build_target_request", side_effect=rebuild), patch("classifier._call_llm") as api:
            with self.assertRaises(ValueError):
                self.review.classify("endpoint", "model", consent=True)
        api.assert_not_called()

    def test_empty_classification_remains_unclassified(self):
        self.rows = []
        self.classify()
        self.assertEqual(self.review.plans, [])
        self.assertEqual(self.review.pending, ["f_1", "f_2"])
        with self.assertRaises(ValueError):
            self.review.execute(str(self.root))
        self.mocks["executor.execute_plan"].assert_not_called()
