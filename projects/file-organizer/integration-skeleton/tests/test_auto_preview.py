"""실제 tkinter 위젯과 Mock API/실행 모듈을 사용한 자동 미리보기 테스트."""

import json
import threading
import time
import tkinter as tk
import unittest

import pytest
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from unittest.mock import patch

from auto_preview import ReviewWindow
from auto_review import AutoReview
from scanner import inspect_event_file
from watch_monitor import WatchNotice, fingerprint
from watch_panel import WatchWindow


@pytest.mark.usefixtures("gui_root")
class AutoPreviewTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.source, self.target = self.directory / "source", self.directory / "target"
        self.source.mkdir()
        (self.target / "docs").mkdir(parents=True)
        path = self.source / "report.pdf"
        path.write_bytes(b"data")
        file, metadata = inspect_event_file(str(self.source), str(path))
        file.update(file_id="f_1", selected=True)
        self.notice = WatchNotice("ready", str(self.source), path.name, file, signature=fingerprint(metadata))
        self.review = AutoReview([self.notice], [str(self.target)])
        self.mocks = {}
        for name in ("safety.validate_roots", "safety.validate_plan", "safety.check_execution_support",
                     "safety.check_symlink_permission", "executor.validate_execution", "executor.execute_plan"):
            patcher = patch(name)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        self.mocks["executor.execute_plan"].return_value = [{"status": "COMMITTED"}]
        response = json.dumps([{"file_id": "f_1", "target_id": "t_0001", "target_rel_path": "docs/report.pdf", "reason": "테스트 분류"}])
        api = patch("classifier._call_llm", return_value=response)
        self.api = api.start()
        self.addCleanup(api.stop)
        self.window = ReviewWindow(self.root, self.review)
        self.window.withdraw()
        self.addCleanup(lambda: self.window.destroy() if not self.window.closed else None)
        for name in ("deiconify", "lift"):
            patcher = patch.object(self.window, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.wait(lambda: not self.window.busy)
        self.window.endpoint.set("https://llm.invalid/v1/chat/completions")
        self.window.model.set("test-model")

    def wait(self, condition):
        deadline = time.monotonic() + 4
        while not condition() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertTrue(condition())

    def classify(self):
        self.window.send()
        self.wait(lambda: not self.window.busy)
        self.assertEqual(self.window.stage, "review")

    def select_item(self):
        node = next(iter(self.window.positions))
        self.window.after_tree.selection_set(node)

    def test_prepared_request_is_visible_and_not_sent_until_click(self):
        self.assertEqual(self.window.stage, "consent")
        payload = self.window.payload.get("1.0", "end")
        self.assertIn("report.pdf", payload)
        self.assertNotIn(str(self.source), payload)
        self.assertEqual(json.loads(payload)["excerpts"], [])
        self.api.assert_not_called()
        self.classify()
        self.window.send()
        self.api.assert_called_once()
        self.assertEqual(len(self.window.positions), 1)
        self.select_item()
        self.window.show_reason()
        self.assertIn("테스트 분류", self.window.reason.get())
        self.assertFalse(self.review.plans[0]["items"][0]["approved"])
        self.mocks["executor.execute_plan"].assert_not_called()

    def test_execution_environment_error_does_not_hide_classification(self):
        self.mocks["safety.check_execution_support"].side_effect = RuntimeError("pywin32 missing")
        self.classify()
        self.api.assert_called_once()
        self.assertEqual(len(self.window.positions), 1)
        self.assertIn("pywin32 missing", self.window.status.get())
        self.assertEqual(str(self.window.execute_button.cget("state")), "disabled")

    def test_partial_failure_publishes_results_and_allows_successful_target_undo(self):
        self.classify()
        self.select_item()
        self.window.approve(True)
        snapshots = []
        self.window.on_results = lambda rows: snapshots.append([row["status"] for row in rows])
        def failed_batch(*args, **kwargs):
            self.review.attempted = True
            self.review.results = [dict(output_root=str(self.target), journal_path=str(self.directory / "first.jsonl"),
                                        job_id="job1", status="COMMITTED", entries=[], message=""),
                                   dict(output_root=str(self.directory / "second"), journal_path=str(self.directory / "second.jsonl"),
                                        job_id="", status="FAILED", entries=[], message="locked")]
            raise OSError("second target locked")
        with patch.object(self.review, "execute", side_effect=failed_batch), patch(
            "auto_preview.messagebox.askyesno", return_value=True
        ), patch("auto_preview.filedialog.askdirectory", return_value=str(self.directory)):
            self.window.execute()
            self.wait(lambda: not self.window.busy)
        self.assertEqual(self.window.stage, "failed")
        self.assertEqual(snapshots[-1], ["COMMITTED", "FAILED"])
        self.assertIn("first.jsonl", self.window.results_tree.item("0", "values")[2])
        self.window.results_tree.selection_set("0")
        with patch("auto_preview.messagebox.askyesno", return_value=True), patch(
            "executor.rollback_job", return_value=[{"status": "ROLLED_BACK"}]
        ) as undo:
            self.window.rollback()
            self.wait(lambda: not self.window.busy)
        undo.assert_called_once_with(str(self.directory / "first.jsonl"))
        self.assertEqual(snapshots[-1], ["ROLLED_BACK", "FAILED"])

    def test_edit_requires_reapproval_and_final_execution_is_separate(self):
        self.classify()
        self.select_item()
        self.window.approve(True)
        self.select_item()
        with patch("auto_preview.simpledialog.askstring", return_value="docs/changed.pdf"):
            self.window.edit()
        self.wait(lambda: not self.window.busy)
        self.assertFalse(self.review.plans[0]["items"][0]["approved"])
        self.select_item()
        self.window.approve(True)
        with patch("auto_preview.messagebox.askyesno", return_value=False):
            self.window.execute()
        self.mocks["executor.execute_plan"].assert_not_called()
        with patch("auto_preview.messagebox.askyesno", return_value=True), patch(
            "auto_preview.filedialog.askdirectory", return_value=str(self.directory)
        ):
            self.window.execute()
            self.window.execute()
            self.wait(lambda: not self.window.busy)
        self.assertEqual(self.window.stage, "done")
        self.mocks["executor.execute_plan"].assert_called_once()
        self.assertIn("COMMITTED", self.window.status.get())

    def test_main_window_undo_updates_review_without_republishing(self):
        committed = dict(output_root=str(self.target), journal_path=str(self.directory / "job.jsonl"),
                         job_id="job", status="COMMITTED", entries=[], message="")
        self.review.results = [committed]
        self.window.render_results()
        self.window.results_tree.selection_set("0")
        self.window.buttons()
        self.assertEqual(str(self.window.rollback_button.cget("state")), "normal")
        updates = []
        self.window.on_results = updates.append
        self.window.sync_results([{**committed, "status": "ROLLED_BACK"}])
        self.assertEqual(self.review.results[0]["status"], "ROLLED_BACK")
        self.assertEqual(self.window.results_tree.item("0", "values")[1], "되돌림")
        self.assertEqual(str(self.window.rollback_button.cget("state")), "disabled")
        self.assertEqual(updates, [])

    def test_watch_row_tracks_consent_and_completed_classification(self):
        watch = WatchWindow(self.root, lambda: ([str(self.source)], [str(self.target)]))
        watch.withdraw()
        try:
            watch.phase = "running"
            watch.auto_review.set(True)
            watch.notices.put(self.notice)
            self.wait(lambda: watch.review_window is not None and watch.review_window.stage == "consent")
            row, = watch.tree.get_children()
            self.assertIn("미전송", watch.tree.item(row, "values")[2])
            watch.review_window.send()
            self.assertIn("전송 동의", watch.tree.item(row, "values")[2])
            self.wait(lambda: watch.review_window.stage == "review")
            self.assertEqual(watch.tree.item(row, "values")[2], "전송·분류 완료")
            previous = watch.review_window
            path = self.source / self.notice.rel_path
            path.write_bytes(b"updated document")
            file, metadata = inspect_event_file(str(self.source), str(path))
            file.update(file_id=self.notice.file["file_id"], selected=True)
            updated = WatchNotice("ready", str(self.source), path.name, file, signature=fingerprint(metadata))
            watch.notices.put(WatchNotice("invalidated", str(self.source), path.name, message="파일 변경"))
            watch.notices.put(updated)
            self.wait(lambda: watch.review_window is not previous and watch.review_window.stage == "consent")
            self.assertIn("미전송", watch.tree.item(row, "values")[2])
            self.api.assert_called_once()
        finally:
            watch.close()

    def test_journal_dialog_collects_every_approved_volume_before_execution(self):
        self.classify()
        item = {**self.review.plans[0]["items"][0], "approved": True}
        self.review.plans = [{"items": [item], "output_root": root}
                             for root in ("C:/one", "C:/two", "D:/three")]
        with patch("auto_preview.Path", PureWindowsPath), patch("auto_preview.messagebox.askyesno", return_value=True), patch(
            "auto_preview.filedialog.askdirectory", side_effect=["C:/logs", "", "C:/logs", "D:/logs"]
        ) as choose, patch.object(self.window, "submit") as submit:
            self.window.execute()
            submit.assert_not_called()
            self.window.execute()
            operation = submit.call_args.args[1]
            self.assertEqual(operation.args, ({"c:\\": "C:/logs", "d:\\": "D:/logs"},))
            self.assertEqual(choose.call_count, 4)

    def test_close_before_consent_never_sends_or_executes(self):
        self.window.close()
        self.assertTrue(self.review.cancelled.is_set())
        self.api.assert_not_called()
        self.mocks["executor.execute_plan"].assert_not_called()

    def test_move_mode_requires_first_warning(self):
        self.window.mode.set("move")
        with patch("auto_preview.messagebox.askyesno", return_value=False):
            self.window.send()
        self.api.assert_not_called()
        self.assertEqual(self.window.mode.get(), "symlink")

    def test_unimplemented_safety_is_shown_as_failure(self):
        self.mocks["safety.validate_roots"].side_effect = NotImplementedError("validate_roots")
        self.window.send()
        self.wait(lambda: not self.window.busy)
        self.assertEqual(self.window.stage, "failed")
        self.assertIn("아직 구현되지", self.window.status.get())
        self.api.assert_not_called()
        self.assertEqual(str(self.window.execute_button.cget("state")), "disabled")

    def test_close_during_llm_wait_discards_response(self):
        started, release = threading.Event(), threading.Event()
        response = self.api.return_value
        def answer(*args, **kwargs):
            started.set()
            release.wait(3)
            return response
        self.api.side_effect = answer
        try:
            self.window.send()
            # 실제 GUI처럼 메인 이벤트 루프를 유지하면서 작업 시작을 기다린다.
            self.wait(started.is_set)
            self.window.close()
            self.assertTrue(self.review.cancelled.is_set())
        finally:
            release.set()
        self.mocks["executor.execute_plan"].assert_not_called()

    def test_watch_auto_review_opens_once_and_stopping_invalidates_it(self):
        watch = WatchWindow(self.root, lambda: ([str(self.source)], [str(self.target)]))
        watch.withdraw()
        try:
            watch.phase = "running"
            watch.auto_review.set(True)
            watch.notices.put(self.notice)
            watch.notices.put(self.notice)
            with patch("watch_panel.ReviewWindow") as dialog:
                dialog.return_value.winfo_exists.return_value = True
                watch.after_cancel(watch.poll_id)
                watch.poll()
                watch.after_cancel(watch.poll_id)
                watch.poll()
                dialog.assert_called_once()
                watch.configuration_changed()
                dialog.return_value.invalidate.assert_called_once()
                dialog.return_value.winfo_exists.return_value = False
        finally:
            watch.close()
