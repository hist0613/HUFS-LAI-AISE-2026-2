"""숨긴 GUI와 모의 감시 세션으로 표시·종료·설정 변경을 검증한다."""

import queue
import threading
import tkinter as tk
import unittest

import pytest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import watch_panel
from watch_monitor import WatchNotice
from test_contracts import sample_file


@pytest.mark.usefixtures("gui_root")
class WatchWindowTests(unittest.TestCase):
    def setUp(self):
        self.window = watch_panel.WatchWindow(self.root, lambda: (["source"], ["target"]))
        self.window.withdraw()
        self.addCleanup(lambda: self.window.close() if not self.window.closed else None)

    def poll(self):
        self.window.after_cancel(self.window.poll_id)
        self.window.poll()

    def test_ready_duplicate_and_invalidated_notices(self):
        self.window.phase = "running"
        notice = WatchNotice("ready", "source", "report.pdf", sample_file())
        self.window.notices.put(notice)
        self.window.notices.put(notice)
        self.poll()
        self.assertEqual(len(self.window.tree.get_children()), 1)
        self.assertEqual(len(self.window.ready), 1)
        self.window.notices.put(WatchNotice("invalidated", "source", "report.pdf", message="변경됨"))
        self.poll()
        self.assertEqual(self.window.ready, {})
        row, = self.window.tree.get_children()
        self.assertEqual(self.window.tree.item(row, "values")[-1], "변경됨")

    def test_start_once_and_stop_ignores_late_result(self):
        self.window.on_state = Mock()
        with patch("watch_panel.threading.Thread") as thread:
            self.window.start()
            self.window.start()
            thread.return_value.start.assert_called_once()
            arguments = thread.call_args.kwargs["args"]
            self.assertEqual(arguments[:3], (["source"], ["target"], True))
        self.window.notices.put(WatchNotice("started"))
        self.poll()
        self.assertEqual(self.window.phase, "running")
        self.window.stop()
        self.assertEqual(self.window.status.get(), "감시 종료 중…")
        self.assertTrue(self.window.stop_requested.is_set())
        self.window.notices.put(WatchNotice("ready", "source", "report.pdf", sample_file()))
        self.window.notices.put(WatchNotice("stopped"))
        self.poll()
        self.assertEqual(self.window.phase, "stopped")
        self.assertEqual(self.window.status.get(), "감시 종료")
        self.window.on_state.assert_called_with("stopped", "감시 종료")
        self.assertFalse(self.window.ready)
        self.assertEqual(str(self.window.review_button.cget("state")), "disabled")

    def test_configuration_change_clears_previous_files_and_stops(self):
        self.window.phase = "running"
        self.window.notices.put(WatchNotice("ready", "source", "report.pdf", sample_file()))
        self.poll()
        self.window.configuration_changed()
        self.assertTrue(self.window.stop_requested.is_set())
        self.assertFalse(self.window.tree.get_children())
        self.assertFalse(self.window.ready)
        self.assertIn("설정이 변경", self.window.status.get())

    def test_close_requests_shutdown_without_waiting_on_worker(self):
        self.window.phase = "starting"
        self.window.close()
        self.assertTrue(self.window.stop_requested.is_set())
        self.assertTrue(self.window.closed)

    def test_errors_remain_visible_after_stopped(self):
        self.window.notices.put(WatchNotice("error", message="권한 오류"))
        self.window.notices.put(WatchNotice("stopped"))
        self.poll()
        self.assertIn("권한 오류", self.window.status.get())


class SessionTests(unittest.TestCase):
    def test_configuration_is_validated_and_monitor_is_stopped(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            source, target = root / "source", root / "target"
            source.mkdir()
            target.mkdir()
            notices, stop = queue.Queue(), threading.Event()
            monitor = Mock()
            monitor.start.side_effect = stop.set
            with patch("watch_panel.FileMonitor", return_value=monitor) as factory:
                watch_panel.run_session([str(source)], [str(target)], True, stop, notices)
            factory.assert_called_once_with([str(source)], notices, recursive=True)
            monitor.stop.assert_called_once()
            self.assertEqual([notices.get_nowait().kind for _ in range(notices.qsize())], ["started", "stopped"])

    def test_invalid_settings_and_missing_dependency_are_reported(self):
        notices = queue.Queue()
        with patch("watch_panel.FileMonitor") as factory:
            watch_panel.run_session([], [], False, threading.Event(), notices)
            factory.assert_not_called()
        self.assertEqual([notices.get_nowait().kind for _ in range(notices.qsize())], ["error", "stopped"])
        with patch("folder_config.validate_folder_lists", return_value={"source_roots": ["source"]}), patch(
            "watch_panel.FileMonitor"
        ) as factory:
            factory.return_value.start.side_effect = ModuleNotFoundError("watchdog")
            watch_panel.run_session(["source"], ["target"], False, threading.Event(), notices)
            factory.return_value.stop.assert_called_once()
        error = notices.get_nowait()
        self.assertIn("watchdog", error.message)
        self.assertEqual(notices.get_nowait().kind, "stopped")

    def test_delayed_stop_is_not_reported_complete_before_threads_finish(self):
        notices, stop = queue.Queue(), threading.Event()
        monitor = Mock()
        monitor.start.side_effect = stop.set
        monitor.stop.side_effect = RuntimeError("종료 지연")
        monitor.observer.ident = monitor.worker.ident = 1
        def before_join():
            self.assertNotIn("stopped", [notice.kind for notice in notices.queue])
        monitor.observer.join.side_effect = before_join
        monitor.worker.join.side_effect = before_join
        with patch("folder_config.validate_folder_lists", return_value={"source_roots": ["source"]}), patch(
            "watch_panel.FileMonitor", return_value=monitor
        ):
            watch_panel.run_session(["source"], ["target"], False, stop, notices)
        monitor.observer.join.assert_called_once()
        monitor.worker.join.assert_called_once()
        self.assertEqual([notices.get_nowait().kind for _ in range(notices.qsize())], ["started", "error", "stopped"])
