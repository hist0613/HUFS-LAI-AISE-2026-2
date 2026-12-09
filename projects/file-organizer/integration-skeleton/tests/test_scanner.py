import os
import stat
import sys
import unittest
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

if __name__ == "__main__":
    # 파일을 직접 실행할 때 통합 스켈레톤의 모듈을 찾을 수 있게 한다.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner import scan_files


class ScannerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, relative_path):
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"abc")
        return path

    def test_sorted_metadata_and_initial_selection(self):
        self.write("notes")
        path = self.write("docs/보고서.PDF")
        os.utime(path, (0, 0))
        expected_permission_fields = {}
        if os.name == "nt":
            path.chmod(stat.S_IREAD)
            self.addCleanup(path.chmod, stat.S_IWRITE)
            expected_permission_fields = {"permissions": {"read_only": True}}

        result = scan_files(str(self.root), modified_from=datetime(1970, 1, 1, tzinfo=timezone.utc))
        self.assertEqual([file["rel_path"] for file in result], ["docs/보고서.PDF", "notes"])
        self.assertEqual(
            result[0],
            {
                "file_id": "f_0001",
                "rel_path": "docs/보고서.PDF",
                "name": "보고서.PDF",
                "ext": ".pdf",
                "size_bytes": 3,
                "mtime": "1970-01-01T00:00:00Z",
                "mtime_ns": 0,
                "selected": False,
                **expected_permission_fields,
            },
        )
        self.assertEqual(result[1]["ext"], "")
        self.assertEqual(result[1]["file_id"], "f_0002")
        if os.name == "nt":
            self.assertEqual(result[1]["permissions"], {"read_only": False})
        self.assertEqual(scan_files(str(self.root)), result)

    def test_default_exclusions_skip_dotfiles_system_names_and_git_directories(self):
        for path in (
            "visible.txt",
            ".git/config",
            "nested/.git/HEAD",
            ".hidden/inside.txt",
            "nested/.hidden.txt",
            "nested/.DS_Store",
            "Desktop.INI",
        ):
            self.write(path)
        self.assertEqual([file["rel_path"] for file in scan_files(str(self.root))], ["visible.txt"])

    def test_depth_and_exclusions(self):
        for path in (
            "top.txt",
            "docs/one.txt",
            "docs/private/two.txt",
            "docs/extra/three.txt",
            "public/private/four.txt",
        ):
            self.write(path)
        for depth, expected in (
            (0, ["top.txt"]),
            (1, ["docs/one.txt", "top.txt"]),
            (None, ["docs/extra/three.txt", "docs/one.txt", "public/private/four.txt", "top.txt"]),
        ):
            with self.subTest(depth=depth):
                result = scan_files(str(self.root), max_depth=depth, exclude_dirs=("docs/private",))
                self.assertEqual([file["rel_path"] for file in result], expected)

    def test_symbolic_links_are_skipped(self):
        path = self.write("docs/original.txt")
        try:
            (self.root / "alias").symlink_to(path.parent, target_is_directory=True)
            (self.root / "copy.txt").symlink_to(path)
        except OSError as exc:
            self.skipTest(f"Cannot create symlinks: {exc}")
        self.assertEqual([file["rel_path"] for file in scan_files(str(self.root))], ["docs/original.txt"])

    @unittest.skipUnless(os.name == "nt", "Windows file attributes")
    def test_windows_hidden_and_system_attributes_are_excluded(self):
        from ctypes import windll

        self.write("visible.txt")
        for prefix, attribute in (("hidden", stat.FILE_ATTRIBUTE_HIDDEN), ("system", stat.FILE_ATTRIBUTE_SYSTEM)):
            file = self.write(f"{prefix}.txt")
            directory = self.write(f"{prefix}/inside.txt").parent
            for item in (file, directory):
                self.assertTrue(windll.kernel32.SetFileAttributesW(str(item), attribute))
        self.assertEqual([file["rel_path"] for file in scan_files(str(self.root))], ["visible.txt"])

    @unittest.skipUnless(os.name == "nt", "Windows scan failure reporting")
    def test_warns_and_excludes_files_whose_permission_lookup_fails(self):
        visible = self.write("visible.txt")
        blocked = self.write("blocked.txt")
        with os.scandir(self.root) as entries:
            (allowed,) = [entry for entry in entries if entry.name == visible.name]
        denied = SimpleNamespace(name=blocked.name, path=str(blocked), stat=Mock(side_effect=PermissionError("denied")))

        with patch("scanner.os.scandir", return_value=nullcontext([denied, allowed])):
            with self.assertLogs("scanner", level="WARNING") as messages:
                result = scan_files(str(self.root))

        self.assertEqual([file["rel_path"] for file in result], ["visible.txt"])
        self.assertEqual(result[0]["file_id"], "f_0001")
        self.assertIn("권한 조회 실패", messages.output[0])
        self.assertIn("blocked.txt", messages.output[0])

    @unittest.skipUnless(os.name == "nt", "Windows scan failure reporting")
    def test_warns_and_continues_when_a_subdirectory_cannot_be_scanned(self):
        blocked = self.write("blocked/invisible.txt").parent
        self.write("public/visible.txt")
        scandir = os.scandir

        def open_directory(path):
            if Path(path) == blocked:
                raise PermissionError("denied")
            return scandir(path)

        with patch("scanner.os.scandir", side_effect=open_directory):
            with self.assertLogs("scanner", level="WARNING") as messages:
                result = scan_files(str(self.root))

        self.assertEqual([file["rel_path"] for file in result], ["public/visible.txt"])
        self.assertIn("권한 조회 실패", messages.output[0])
        self.assertIn("blocked", messages.output[0])

    def write_at(self, relative_path, modified):
        path = self.write(relative_path)
        stamp = modified.timestamp()
        os.utime(path, (stamp, stamp))

    def test_modified_date_bounds_are_local_and_inclusive(self):
        self.write_at("before.txt", datetime(2026, 12, 1, 23, 59, 59))
        self.write_at("start.txt", datetime(2026, 12, 2, 0, 0))
        self.write_at("end.txt", datetime(2026, 12, 3, 23, 59, 59))
        self.write_at("after.txt", datetime(2026, 12, 4, 0, 0))
        start, end = date(2026, 12, 2), date(2026, 12, 3)
        cases = [
            ({"modified_from": start}, ["after.txt", "end.txt", "start.txt"]),
            ({"modified_to": end}, ["before.txt", "end.txt", "start.txt"]),
            ({"modified_from": start, "modified_to": end}, ["end.txt", "start.txt"]),
            ({"modified_from": start, "modified_to": start}, ["start.txt"]),
        ]
        for options, expected in cases:
            with self.subTest(options=options):
                self.assertEqual([file["rel_path"] for file in scan_files(str(self.root), **options)], expected)

    def test_extensions_accept_case_and_optional_dot_and_default_to_all_files(self):
        paths = ["archive.DOCX/notes.TXT", "archive.tar.gz", "image.jpg", "plain", "report.PDF"]
        for path in paths:
            self.write(path)
        self.assertEqual([file["rel_path"] for file in scan_files(str(self.root))], sorted(paths))

        files = scan_files(str(self.root), extensions=("PDF", ".txt", ".pdf"))
        self.assertEqual([file["rel_path"] for file in files], ["archive.DOCX/notes.TXT", "report.PDF"])
        self.assertEqual([file["ext"] for file in files], [".txt", ".pdf"])

    def test_date_and_extension_filters_preserve_depth_exclusions_and_file_ids(self):
        same_day = datetime(2026, 12, 3, 12, 0)
        for path in ("docs/match.pdf", "docs/note.md", "docs/sub/deep.pdf", "private/secret.pdf", "readme.TXT"):
            self.write_at(path, same_day)
        self.write_at("old.pdf", datetime(2026, 12, 2, 12, 0))

        files = scan_files(
            str(self.root),
            max_depth=1,
            exclude_dirs=("private",),
            modified_from=same_day.date(),
            modified_to=same_day.date(),
            extensions=(".PDF", "TXT"),
        )
        self.assertEqual(
            [(file["file_id"], file["rel_path"], file["selected"]) for file in files],
            [("f_0001", "docs/match.pdf", False), ("f_0002", "readme.TXT", False)],
        )

    def test_utc_bounds_use_the_same_second_as_serialized_mtime(self):
        edge = datetime(2026, 12, 8, 17, 30, tzinfo=timezone.utc)
        self.write_at("previous.txt", edge - timedelta(seconds=1))
        self.write_at("exact.txt", edge)
        self.write_at("same-second.txt", edge + timedelta(milliseconds=750))
        self.write_at("next.txt", edge + timedelta(seconds=1))
        end_in_korea = edge.astimezone(timezone(timedelta(hours=9)))

        files = scan_files(str(self.root), modified_from=edge, modified_to=end_in_korea)

        self.assertEqual([file["rel_path"] for file in files], ["exact.txt", "same-second.txt"])
        self.assertTrue(all(file["mtime"] == "2026-12-08T17:30:00Z" for file in files))

    def test_local_dates_and_utc_bounds_can_be_combined(self):
        midnight = datetime(2026, 12, 9)
        utc_midnight = midnight.astimezone(timezone.utc)
        self.write_at("before.txt", midnight - timedelta(seconds=1))
        self.write_at("exact.txt", midnight)
        self.write_at("later.txt", midnight + timedelta(seconds=1))

        files = scan_files(str(self.root), modified_from=midnight.date(), modified_to=utc_midnight)

        self.assertEqual([file["rel_path"] for file in files], ["exact.txt"])
        with self.assertRaises(ValueError):
            scan_files(str(self.root), modified_from=utc_midnight, modified_to=date(2026, 12, 8))

    def test_rejects_invalid_date_bounds_and_extensions(self):
        earlier = date(2026, 12, 1)
        later = date(2026, 12, 2)
        for options in (
            {"modified_from": later, "modified_to": earlier},
            {"modified_from": datetime(2026, 12, 1, 12)},
            {"modified_to": "2026-12-01"},
            {"extensions": ("docs/pdf",)},
            {"extensions": (".",)},
            {"extensions": "pdf"},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                scan_files(str(self.root), **options)

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            scan_files("relative")
        with self.assertRaises(ValueError):
            scan_files(str(self.root), max_depth=-1)
        for path in ("..", "docs/../other", "C:other", "/other", "docs\\other"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                scan_files(str(self.root), exclude_dirs=(path,))
        with self.assertRaises(FileNotFoundError):
            scan_files(str(self.root / "missing"))
        with self.assertRaises(NotADirectoryError):
            scan_files(str(self.write("file.txt")))


if __name__ == "__main__":
    unittest.main()
