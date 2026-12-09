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
        # 수동 계획은 새 Target을 허용한다. 자동 감시 설정은 별도로 기존 폴더만 허용한다.
        self.assertEqual(content.build_llm_request(self.files, str(self.root / "missing"), [])["output_dirs"], [])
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
import json
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

if __name__ == "__main__":
    # 파일을 직접 실행할 때 통합 스켈레톤의 모듈을 찾을 수 있게 한다.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cli import select_files
from content import build_llm_request, extract_excerpts
from scanner import scan_files
from test_contracts import sample_file


class ContentTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def selected_files(self):
        return [{**file, "selected": True} for file in scan_files(str(self.root))]

    def test_reads_only_allowed_selected_documents_and_limits_characters(self):
        (self.root / "notes.TXT").write_text("가나다라마", encoding="utf-8-sig")
        (self.root / "readme.md").write_text("# 제목", encoding="utf-8")
        (self.root / "skip.md").write_text("private", encoding="utf-8")
        notes, readme, skipped = self.selected_files()
        skipped["rel_path"] = "../outside.md"
        result = extract_excerpts(
            str(self.root), [notes, readme, skipped], allowed_ids=[notes["file_id"], readme["file_id"]], max_chars=3
        )
        self.assertEqual(
            result,
            [
                {"file_id": notes["file_id"], "text": "가나다", "error": None},
                {"file_id": readme["file_id"], "text": "# 제", "error": None},
            ],
        )

    def test_rejects_unknown_or_unselected_ids_before_reading(self):
        selected, unselected = sample_file("ok"), sample_file("off", False)
        for invalid_id in ("missing", "off"):
            with self.subTest(file_id=invalid_id), patch.object(Path, "open") as open_file:
                with self.assertRaises(ValueError):
                    extract_excerpts(
                        str(self.root), [selected, unselected], allowed_ids=["ok", invalid_id], max_chars=2
                    )
                open_file.assert_not_called()

    def test_rejects_invalid_length_and_path(self):
        for limit in (0, -1):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                extract_excerpts(str(self.root), [], allowed_ids=[], max_chars=limit)
        for path in ("../private.txt", "nested/../private.txt", "C:private.txt", "/private.txt", "nested\\private.txt"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                file = {**sample_file("one"), "rel_path": path}
                extract_excerpts(str(self.root), [file], allowed_ids=["one"], max_chars=4)

    def test_missing_unsupported_and_invalid_text_are_individual_errors(self):
        (self.root / "broken.txt").write_bytes(b"\xff")
        (self.root / "gone.txt").touch()
        (self.root / "image.png").touch()
        (self.root / "ok.txt").write_text("OK", encoding="utf-8")
        files = self.selected_files()
        (self.root / "gone.txt").unlink()
        result = extract_excerpts(str(self.root), files, allowed_ids=[file["file_id"] for file in files], max_chars=8)
        self.assertEqual([excerpt["text"] for excerpt in result], ["", "", "", "OK"])
        self.assertTrue(all(excerpt["error"] for excerpt in result[:3]))
        self.assertIsNone(result[3]["error"])

    def test_request_contains_only_selected_files_and_successful_excerpts(self):
        (self.root / "문서" / "보고서").mkdir(parents=True)
        (self.root / "사진").mkdir()
        (self.root / "root.txt").touch()
        first, second, unselected = sample_file("ok"), sample_file("failed"), sample_file("off", False)
        ok = {"file_id": "ok", "text": "preview", "error": None}
        failure = {"file_id": "failed", "text": "", "error": "unreadable"}
        request = build_llm_request([first, second, unselected], str(self.root), [ok, failure])
        self.assertEqual(
            request, {"files": [first, second], "output_dirs": ["문서", "문서/보고서", "사진"], "excerpts": [ok]}
        )
        self.assertNotIn(str(self.root), json.dumps(request))
        self.assertIsNot(request["files"][0], first)
        self.assertIsNot(request["excerpts"][0], ok)

    def test_request_without_existing_output_directory_or_excerpts(self):
        file = sample_file("ok")
        result = build_llm_request([file], str(self.root / "new"), [])
        self.assertEqual(result, {"files": [file], "output_dirs": [], "excerpts": []})

    def test_request_rejects_body_for_unselected_file_and_absolute_metadata(self):
        bad_excerpt = {"file_id": "other", "text": "private", "error": None}
        with self.assertRaises(ValueError):
            build_llm_request([sample_file("other", False)], str(self.root), [bad_excerpt])
        with self.assertRaises(ValueError):
            build_llm_request([{**sample_file("ok"), "rel_path": "/private.txt"}], str(self.root), [])

    def test_request_validates_ids_of_failed_excerpts_before_filtering(self):
        selected = sample_file("ok")
        unselected = sample_file("off", False)
        success = {"file_id": "ok", "text": "preview", "error": None}
        for bad_id in ("missing", "off", "ok"):
            with self.subTest(file_id=bad_id), self.assertRaises(ValueError):
                failed = {"file_id": bad_id, "text": "", "error": "unreadable"}
                build_llm_request([selected, unselected], str(self.root), [failed, success])

    def test_selected_file_keeps_same_id_through_to_request(self):
        (self.root / "first.md").write_text("include", encoding="utf-8")
        (self.root / "second.md").write_text("exclude", encoding="utf-8")
        files = scan_files(str(self.root))
        with patch("builtins.input", side_effect=["1", "done"]), redirect_stdout(StringIO()):
            selected = select_files(files)
        excerpts = extract_excerpts(str(self.root), selected, allowed_ids=[files[0]["file_id"]], max_chars=3)
        request = build_llm_request(selected, str(self.root / "new-output"), excerpts)
        metadata = {key: value for key, value in files[0].items() if key not in ("permissions", "mtime_ns")}
        self.assertEqual(request["files"], [{**metadata, "selected": True}])
        self.assertNotIn("permissions", request["files"][0])
        self.assertNotIn("mtime_ns", request["files"][0])
        self.assertEqual(request["excerpts"], [{"file_id": files[0]["file_id"], "text": "inc", "error": None}])

    def test_directory_links_are_neither_read_nor_listed_in_request(self):
        base = self.root / "base"
        external = self.root / "external"
        base.mkdir()
        external.mkdir()
        (external / "private.txt").write_text("private", encoding="utf-8")
        try:
            (base / "alias").symlink_to(external, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Cannot create symlinks: {exc}")
        file = {**sample_file("id"), "rel_path": "alias/private.txt", "name": "private.txt"}
        with self.assertRaises(ValueError):
            extract_excerpts(str(base), [file], allowed_ids=["id"], max_chars=8)
        request = build_llm_request([], str(base), [])
        self.assertEqual(request["output_dirs"], [])


if __name__ == "__main__":
    unittest.main()
