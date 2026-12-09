"""이벤트와 시계를 주입한 단위 테스트 + 설치된 Watchdog의 실제 임시 폴더 테스트."""

import importlib.util
import queue
import stat
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import scanner
from watch_monitor import FileMonitor


def event(kind, path, destination="", directory=False):
    return SimpleNamespace(event_type=kind, src_path=str(path), dest_path=str(destination), is_directory=directory)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "source"
        self.other = self.root / "kakao"
        self.source.mkdir()
        self.other.mkdir()
        self.notices = queue.Queue()
        self.monitor = FileMonitor([str(self.source), str(self.other)], self.notices,
                                   stable_seconds=1, check_interval=0.1, max_wait=5)
        self.path = self.source / "report.pdf"

    def send(self, kind, path=None, destination="", root=None, directory=False):
        self.monitor.enqueue(str(root or self.source), event(kind, path or self.path, destination, directory))

    def drain(self):
        result = []
        while not self.notices.empty():
            result.append(self.notices.get_nowait())
        return result

    def test_created_stable_file_and_duplicate_events(self):
        self.path.write_bytes(b"data")
        with patch("scanner.scan_files", side_effect=AssertionError("전체 재탐색 금지")):
            self.send("created")
            self.send("created")
            self.monitor.step(0)
            self.monitor.step(0.9)
            self.assertTrue(self.notices.empty())
            self.monitor.step(1)
        ready, = self.drain()
        self.assertEqual(ready.kind, "ready")
        self.assertEqual(ready.file["name"], "report.pdf")
        self.assertTrue(ready.file["selected"])
        self.assertIsNotNone(ready.signature)
        self.send("created")
        self.monitor.step(2)
        self.assertEqual(self.drain(), [])
        self.assertEqual(self.path.read_bytes(), b"data")

    def test_copy_growth_resets_stability_and_timeout_is_bounded(self):
        self.path.write_bytes(b"a")
        self.send("created")
        self.monitor.step(0)
        self.path.write_bytes(b"more bytes")
        self.send("modified")
        self.monitor.step(0.5)
        self.monitor.step(1.4)
        self.assertTrue(self.notices.empty())
        self.monitor.step(1.5)
        self.assertEqual(self.drain()[0].file["size_bytes"], 10)
        self.send("deleted")
        self.monitor.step(2)
        self.drain()
        self.send("created")
        self.monitor.step(3)
        for instant in range(4, 9):
            self.path.write_bytes(bytes(instant))
            self.send("modified")
            self.monitor.step(instant)
        errors = self.drain()
        self.assertEqual([notice.kind for notice in errors], ["error"])
        self.assertFalse(self.monitor.pending)

    def test_temporary_rename_and_external_move(self):
        temporary = self.source / "report.pdf.crdownload"
        temporary.write_bytes(b"download")
        self.send("created", temporary)
        self.monitor.step(0)
        self.assertFalse(self.monitor.pending)
        temporary.rename(self.path)
        self.send("moved", temporary, self.path)
        self.monitor.step(1)
        self.monitor.step(2)
        self.assertEqual(self.drain()[0].file["name"], self.path.name)
        outside = self.root / "external.txt"
        outside.write_text("outside", encoding="utf-8")
        destination = self.other / "external.txt"
        outside.rename(destination)
        self.send("moved", outside, destination, root=self.other)
        self.monitor.step(3)
        self.monitor.step(4)
        self.assertEqual(self.drain()[0].source_root, str(self.other))

    def test_existing_modification_is_ignored_and_ready_file_is_invalidated(self):
        self.path.touch()
        self.send("modified")
        self.monitor.step(0)
        self.assertFalse(self.monitor.pending)
        self.send("created")
        self.monitor.step(1)
        self.monitor.step(2)
        self.drain()
        # 파일 상태를 바꾸지 않은 중복 통지는 검토를 폐기하지 않는다.
        self.send("modified")
        self.monitor.step(2.1)
        self.assertFalse(self.drain())
        self.path.write_bytes(b"updated")
        self.send("modified")
        self.send("modified")
        self.monitor.step(3)
        self.assertEqual([notice.kind for notice in self.drain()], ["invalidated"])
        self.path.write_bytes(b"final version")
        self.send("modified")
        self.monitor.step(3.5)
        self.monitor.step(4.2)
        self.assertFalse(self.drain())
        self.monitor.step(4.5)
        ready, = self.drain()
        self.assertEqual(ready.kind, "ready")
        self.assertEqual(ready.file["size_bytes"], len(b"final version"))
        self.assertFalse(self.monitor.pending)

    def test_removed_pending_file_and_permission_failure(self):
        self.path.touch()
        self.send("created")
        self.monitor.step(0)
        self.path.unlink()
        self.monitor.step(1)
        self.assertEqual(self.drain()[0].kind, "invalidated")
        self.path.touch()
        self.send("created")
        with patch("scanner.inspect_event_file", side_effect=PermissionError("denied")):
            self.monitor.step(2)
            self.monitor.step(7)
        self.assertEqual(self.drain()[0].kind, "error")
        self.assertFalse(self.monitor.pending)

    def test_read_access_failure_never_emits_ready(self):
        self.path.touch()
        self.send("created")
        self.monitor.step(0)
        with patch("watch_monitor.Path.open", side_effect=PermissionError("locked")):
            self.monitor.step(1)
            self.monitor.step(5)
        self.assertEqual([notice.kind for notice in self.drain()], ["error"])

    def test_multiple_sources_and_files(self):
        for root in (self.source, self.other):
            for name in ("one.pdf", "two.pdf"):
                path = root / name
                path.touch()
                self.send("created", path, root=root)
        self.monitor.step(0)
        self.monitor.step(1)
        notices = self.drain()
        self.assertEqual(len(notices), 4)
        self.assertEqual(len({(notice.source_root, notice.rel_path) for notice in notices}), 4)

    def test_hidden_temporary_excluded_and_recursive_scope(self):
        self.monitor.recursive = True
        self.monitor.exclude_dirs = ("ignore",)
        names = [".hidden/a.pdf", "ignore/a.pdf", "~$temp.docx", "desktop.ini", "a.tmp", "nested/ok.pdf"]
        for name in names:
            path = self.source / name
            path.parent.mkdir(exist_ok=True)
            path.touch()
            self.send("created", path)
        self.send("created", self.root / "outside.txt")
        self.send("created", self.source / ".." / "outside.txt")
        self.monitor.step(0)
        self.monitor.step(1)
        self.assertEqual([notice.rel_path for notice in self.drain()], ["nested/ok.pdf"])
        self.assertIsNone(scanner.inspect_event_file(str(self.source), str(self.source / "nested/ok.pdf")))

    def test_symlink_and_reparse_metadata_are_excluded(self):
        self.path.touch()
        for mode, attrs in ((stat.S_IFLNK, 0), (stat.S_IFREG, stat.FILE_ATTRIBUTE_REPARSE_POINT),
                            (stat.S_IFREG, stat.FILE_ATTRIBUTE_SYSTEM), (stat.S_IFREG, stat.FILE_ATTRIBUTE_HIDDEN)):
            with patch("scanner.Path.lstat", return_value=SimpleNamespace(st_mode=mode, st_file_attributes=attrs)):
                self.assertIsNone(scanner.inspect_event_file(str(self.source), str(self.path)))

    def test_root_deletion_stops_monitor(self):
        self.send("deleted", self.source, directory=True)
        self.assertTrue(self.monitor.stopped.is_set())
        self.assertEqual(self.drain()[0].kind, "error")

    def test_observer_lifecycle_and_start_failure_cleanup(self):
        events_module = ModuleType("watchdog.events")
        events_module.FileSystemEventHandler = SimpleNamespace
        observers_module = ModuleType("watchdog.observers")
        observer = Mock()
        observer.ident = 1
        observer.is_alive.return_value = True
        observer.stop.side_effect = lambda: setattr(observer.is_alive, "return_value", False)
        observers_module.Observer = Mock(return_value=observer)
        modules = {"watchdog": ModuleType("watchdog"), "watchdog.events": events_module, "watchdog.observers": observers_module}
        with patch.dict("sys.modules", modules):
            self.monitor.start()
            self.assertEqual(observer.schedule.call_count, 2)
            self.assertTrue(self.monitor.is_running())
            self.monitor.stop()
            self.assertFalse(self.monitor.worker.is_alive())
            observer.stop.assert_called_once()
            observer.join.assert_called_once()
            second = FileMonitor([str(self.source)], self.notices)
            observer.schedule.side_effect = PermissionError("denied")
            observer.reset_mock()
            with self.assertRaises(PermissionError):
                second.start()
            observer.stop.assert_called_once()

    def test_invalid_options(self):
        for options in ({"stable_seconds": 0}, {"check_interval": float("nan")}, {"max_wait": 1}):
            with self.assertRaises(ValueError):
                FileMonitor([str(self.source)], self.notices, **options)


@unittest.skipUnless(importlib.util.find_spec("watchdog"), "Watchdog 미설치: 실제 OS 이벤트 테스트 미실행")
class NativeWatchdogTests(unittest.TestCase):
    def test_real_create_move_and_stop_in_temporary_sources(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            sources = [root / "download", root / "kakao"]
            for source in sources:
                source.mkdir()
            (sources[0] / "existing.txt").touch()
            notices = queue.Queue()
            monitor = FileMonitor([str(path) for path in sources], notices,
                                  stable_seconds=0.2, check_interval=0.05, max_wait=5)
            monitor.start()
            try:
                (sources[0] / "new.txt").write_bytes(b"new")
                outside = root / "external.txt"
                outside.write_bytes(b"moved")
                outside.rename(sources[1] / "moved.txt")
                ready = []
                deadline = time.monotonic() + 6
                while len(ready) < 2 and time.monotonic() < deadline:
                    try:
                        notice = notices.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if notice.kind == "ready":
                        ready.append(notice)
                self.assertEqual({notice.rel_path for notice in ready}, {"new.txt", "moved.txt"})
            finally:
                monitor.stop()
            self.assertFalse(monitor.observer.is_alive())
            self.assertFalse(monitor.worker.is_alive())
