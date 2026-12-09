"""요청 구성만 검증한다. 실제 서버·사용자 파일에는 접근하지 않는다."""

import copy
import json
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import classifier
import content
from test_contracts import sample_file


class RequestTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.target = self.root / "target"
        self.target.mkdir()
        self.files = [sample_file(), sample_file("f_0002", False)]

    def build(self, excerpts=None):
        return content.build_llm_request(self.files, str(self.target), excerpts or [])

    def test_selected_metadata_directories_and_allowed_excerpt(self):
        (self.target / "대학교" / "과제").mkdir(parents=True)
        (self.target / ".hidden").mkdir()
        (self.target / "not-a-directory.txt").write_text("private", encoding="utf-8")
        (self.root / "outside").mkdir()
        self.files[0]["private_path"] = str(self.root)
        excerpts = [{"file_id": "f_0001", "text": "허용된 일부 본문", "error": None}]
        original = copy.deepcopy((self.files, excerpts))
        with patch("content.Path.read_text", side_effect=AssertionError("본문 읽기 금지")):
            request = self.build(excerpts)
        self.assertEqual(request["files"], [sample_file()])
        self.assertEqual(request["output_dirs"], ["대학교", "대학교/과제"])
        self.assertEqual(request["excerpts"], excerpts)
        self.assertNotIn(str(self.root), json.dumps(request, ensure_ascii=False))
        self.assertEqual((self.files, excerpts), original)
        request["files"][0]["selected"] = False
        request["excerpts"][0]["text"] = "changed"
        self.assertEqual((self.files, excerpts), original)

    def test_no_consent_or_failed_extraction_has_no_text(self):
        self.assertEqual(self.build()["excerpts"], [])
        self.assertEqual(self.build([{"file_id": "f_0001", "text": "private", "error": "denied"}])["excerpts"], [])
        self.files[0]["selected"] = False
        self.assertEqual(self.build()["files"], [])

    def test_unknown_unselected_duplicate_and_invalid_excerpts(self):
        valid = {"file_id": "f_0001", "text": "ok", "error": None}
        for excerpts in ([{**valid, "file_id": "missing"}], [{**valid, "file_id": "f_0002"}],
                         [valid, valid], [{**valid, "text": 123}]):
            with self.subTest(excerpts=excerpts), self.assertRaises(ValueError):
                self.build(excerpts)

    def test_invalid_ids_and_paths(self):
        for updates in ({"file_id": ""}, {"file_id": "f_0002"}, {"rel_path": "../secret"},
                        {"rel_path": "/secret"}, {"rel_path": "C:/secret"}, {"name": "other.pdf"}):
            self.files = [sample_file(), sample_file("f_0002", False)]
            self.files[0].update(updates)
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.build()

    def test_missing_relative_and_file_roots_and_permission_failure(self):
        with self.assertRaises(FileNotFoundError):
            content.build_llm_request(self.files, str(self.root / "missing"), [])
        (self.root / "file").touch()
        for root in ("relative", str(self.root / "file")):
            with self.assertRaises(ValueError):
                content.build_llm_request(self.files, root, [])
        with patch("content.os.scandir", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                self.build()

    def test_symlink_junction_hidden_and_system_entries_are_not_followed(self):
        entries = []
        for mode, attrs in ((stat.S_IFLNK, 0), (stat.S_IFDIR, stat.FILE_ATTRIBUTE_REPARSE_POINT),
                            (stat.S_IFDIR, stat.FILE_ATTRIBUTE_HIDDEN), (stat.S_IFDIR, stat.FILE_ATTRIBUTE_SYSTEM)):
            entry = MagicMock()
            entry.name = "excluded"
            entry.stat.return_value = SimpleNamespace(st_mode=mode, st_file_attributes=attrs)
            entries.append(entry)
        with patch("content.os.scandir") as scandir:
            scandir.return_value.__enter__.return_value = entries
            self.assertEqual(self.build()["output_dirs"], [])
            scandir.assert_called_once_with(self.target)
        for entry in entries:
            entry.stat.assert_called_once_with(follow_symlinks=False)

    def test_request_connects_to_classifier_without_network_or_approval(self):
        (self.target / "과제").mkdir()
        response = json.dumps([{"file_id": "f_0001", "target_rel_path": "과제/보고서.pdf", "reason": "분류"}])
        with patch("classifier._call_llm", return_value=response) as call:
            items = classifier.classify_llm(self.build(), endpoint="mock", model="mock")
        sent = json.loads(call.call_args.args[1])
        self.assertEqual(sent["output_dirs"], ["과제"])
        self.assertEqual([file["file_id"] for file in sent["files"]], ["f_0001"])
        self.assertEqual(items[0]["target_rel_path"], "과제/보고서.pdf")
        self.assertFalse(items[0]["approved"])
