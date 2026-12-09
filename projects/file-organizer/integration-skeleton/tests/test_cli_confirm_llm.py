"""Role D TDD: cli.confirm_llm_request 입력 검증, 미리보기, 승인 경계 테스트."""

import copy
import inspect
import io
import unittest
from typing import Any, get_type_hints
from unittest.mock import patch

import cli
from models import LLMRequest, ScannedFile


def make_file(file_id: str = "f_0001", rel_path: str = "프로젝트A/보고서.pdf", selected: bool = True) -> ScannedFile:
    return {
        "file_id": file_id,
        "rel_path": rel_path,
        "name": rel_path.rsplit("/", 1)[-1],
        "ext": ".pdf",
        "size_bytes": 1024,
        "mtime": "2026-11-14T10:30:00Z",
        "selected": selected,
    }


def make_request(with_excerpt: bool = False) -> LLMRequest:
    return {
        "files": [make_file()],
        "output_dirs": ["문서", "문서/PDF"] if with_excerpt else [],
        "excerpts": [{"file_id": "f_0001", "text": "2026년 1분기 실적 요약", "error": None}] if with_excerpt else [],
    }


def bad_req(files: Any = None, output_dirs: Any = None, excerpts: Any = None) -> dict[str, Any]:
    return {
        "files": [make_file()] if files is None else files,
        "output_dirs": [] if output_dirs is None else output_dirs,
        "excerpts": [] if excerpts is None else excerpts,
    }


class ConfirmLLMRequestTests(unittest.TestCase):
    def test_approve_variants(self):
        for answer in ("y", "Y", "yes", "YeS", "  yEs  "):
            with self.subTest(answer=answer):
                with patch("builtins.input", return_value=answer), patch("sys.stdout", new_callable=io.StringIO):
                    self.assertTrue(cli.confirm_llm_request(make_request()))

    def test_reject_variants(self):
        for answer in ("n", "N", "no", "No", "  nO  "):
            with self.subTest(answer=answer):
                with patch("builtins.input", return_value=answer), patch("sys.stdout", new_callable=io.StringIO):
                    self.assertFalse(cli.confirm_llm_request(make_request()))

    def test_preview_metadata_only_and_empty_output_dirs(self):
        with patch("builtins.input", return_value="n"), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            result = cli.confirm_llm_request(make_request(with_excerpt=False))
        self.assertFalse(result)
        out = stdout.getvalue()
        for expected in ("f_0001", "프로젝트A/보고서.pdf", "1024", "2026-11-14T10:30:00Z", "없음"):
            self.assertIn(expected, out)

    def test_preview_with_excerpts_and_output_dirs(self):
        with patch("builtins.input", return_value="y"), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            result = cli.confirm_llm_request(make_request(with_excerpt=True))
        self.assertTrue(result)
        self.assertIn("문서/PDF", stdout.getvalue())
        self.assertIn("2026년 1분기 실적 요약", stdout.getvalue())

    def test_sanitizes_ansi_and_control_characters_in_preview(self):
        request: LLMRequest = {
            "files": [make_file(rel_path="폴더/\x1b[31m위조\r파일.txt")],
            "output_dirs": ["정리\x1b[2J폴더"],
            "excerpts": [{"file_id": "f_0001", "text": "본문\x1b[32m강조\r\x00끝", "error": None}],
        }
        with patch("builtins.input", return_value="n"), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.confirm_llm_request(request)
        out = stdout.getvalue()
        for raw_ctrl in ("\x1b", "\r", "\x00"):
            self.assertNotIn(raw_ctrl, out)
        self.assertIn("위조", out)
        self.assertIn("강조", out)

    def test_does_not_mutate_request(self):
        request = make_request(with_excerpt=True)
        original = copy.deepcopy(request)
        with patch("builtins.input", return_value="y"), patch("sys.stdout", new_callable=io.StringIO):
            cli.confirm_llm_request(request)
        self.assertEqual(request, original)

    def test_retries_up_to_three_times_then_accepts_or_rejects(self):
        with patch("builtins.input", side_effect=["", "maybe", "ㅇ", "YeS"]) as mock_input, patch(
            "sys.stdout", new_callable=io.StringIO
        ):
            self.assertTrue(cli.confirm_llm_request(make_request()))
        self.assertEqual(mock_input.call_count, 4)

        with patch("builtins.input", side_effect=["", "maybe", "ㅇ", "NO"]) as mock_input, patch(
            "sys.stdout", new_callable=io.StringIO
        ):
            self.assertFalse(cli.confirm_llm_request(make_request()))
        self.assertEqual(mock_input.call_count, 4)

        with patch("builtins.input", side_effect=["", "maybe", "123", "ok"]) as mock_input, patch(
            "sys.stdout", new_callable=io.StringIO
        ) as stdout:
            self.assertFalse(cli.confirm_llm_request(make_request()))
        self.assertEqual(mock_input.call_count, 4)
        self.assertIn("거절", stdout.getvalue())

    def test_eof_and_keyboard_interrupt_return_false(self):
        for exc in (EOFError(), KeyboardInterrupt()):
            with self.subTest(exc=type(exc).__name__):
                with patch("builtins.input", side_effect=exc), patch("sys.stdout", new_callable=io.StringIO):
                    self.assertFalse(cli.confirm_llm_request(make_request()))

    def test_empty_files_prints_notice_and_returns_false_without_prompt(self):
        request: LLMRequest = {"files": [], "output_dirs": [], "excerpts": []}
        with patch("builtins.input") as mock_input, patch("sys.stdout", new_callable=io.StringIO) as stdout:
            result = cli.confirm_llm_request(request)
        self.assertFalse(result)
        mock_input.assert_not_called()
        self.assertIn("없습니다", stdout.getvalue())

    def test_cli_annotations_resolve(self):
        for name, function in inspect.getmembers(cli, inspect.isfunction):
            if function.__module__ != "cli":
                continue
            hints = get_type_hints(function)
            self.assertIn("return", hints, name)
            for parameter in inspect.signature(function).parameters:
                self.assertIn(parameter, hints, f"{name}.{parameter}")

    def test_invalid_request_raises_value_error_with_cause(self):
        invalid_cases: list[tuple[str, object, tuple[str, ...]]] = [
            ("non_dict", None, ("dict",)),
            ("missing_files_key", {"output_dirs": [], "excerpts": []}, ("필수 키", "files")),
            ("missing_output_dirs_key", {"files": [], "excerpts": []}, ("필수 키", "output_dirs")),
            ("missing_excerpts_key", {"files": [], "output_dirs": []}, ("필수 키", "excerpts")),
            ("files_not_list", bad_req(files="bad"), ("files", "list")),
            ("output_dirs_not_list", bad_req(files=[], output_dirs="bad"), ("output_dirs", "list")),
            ("excerpts_not_list", bad_req(files=[], excerpts="bad"), ("excerpts", "list")),
            ("file_non_dict", bad_req(files=["not-a-dict"]), ("files 항목은 dict",)),
            ("file_missing_key", bad_req(files=[{"file_id": "f_0001"}]), ("files 항목", "필수 키")),
            ("empty_file_id", bad_req(files=[make_file(file_id="")]), ("files 항목", "file_id가 올바르지 않습니다")),
            ("whitespace_file_id", bad_req(files=[make_file(file_id="   ")]), ("files 항목", "file_id가 올바르지 않습니다")),
            ("non_str_file_id", bad_req(files=[{**make_file(), "file_id": 123}]), ("files 항목", "file_id가 올바르지 않습니다")),
            ("duplicate_file_id", bad_req(files=[make_file("f_0001"), make_file("f_0001", "b.pdf")]), ("중복된 file_id", "f_0001")),
            ("non_bool_selected", bad_req(files=[{**make_file(), "selected": "yes"}]), ("selected=False", "f_0001")),
            ("unselected_file", bad_req(files=[make_file(selected=False)]), ("selected=False", "f_0001")),
            ("excerpt_non_dict", bad_req(excerpts=["not-a-dict"]), ("excerpts[0]", "항목은 dict")),
            ("excerpt_missing_key", bad_req(excerpts=[{"file_id": "f_0001"}]), ("excerpts[0]", "필수 키")),
            ("excerpt_empty_file_id", bad_req(excerpts=[{"file_id": "", "text": "내용", "error": None}]), ("excerpts[0]", "file_id가 올바르지 않습니다")),
            ("excerpt_whitespace_file_id", bad_req(excerpts=[{"file_id": "   ", "text": "내용", "error": None}]), ("excerpts[0]", "file_id가 올바르지 않습니다")),
            ("excerpt_non_str_file_id", bad_req(excerpts=[{"file_id": 123, "text": "내용", "error": None}]), ("excerpts[0]", "file_id가 올바르지 않습니다")),
            ("excerpt_with_error", bad_req(excerpts=[{"file_id": "f_0001", "text": "", "error": "암호 보호됨"}]), ("읽기 실패한 본문", "f_0001", "암호 보호됨")),
            ("excerpt_unknown_file_id", bad_req(excerpts=[{"file_id": "f_9999", "text": "내용", "error": None}]), ("없는 file_id", "f_9999")),
            (
                "excerpt_duplicate_file_id",
                bad_req(excerpts=[{"file_id": "f_0001", "text": "1", "error": None}, {"file_id": "f_0001", "text": "2", "error": None}]),
                ("excerpts", "중복된 file_id", "f_0001"),
            ),
        ]

        for label, bad_request, expected_keywords in invalid_cases:
            with self.subTest(case=label):
                with patch("builtins.input") as mock_input:
                    with self.assertRaises(ValueError) as ctx:
                        cli.confirm_llm_request(bad_request)  # type: ignore[arg-type]
                mock_input.assert_not_called()
                message = str(ctx.exception)
                for keyword in expected_keywords:
                    self.assertIn(keyword, message)


if __name__ == "__main__":
    unittest.main()
