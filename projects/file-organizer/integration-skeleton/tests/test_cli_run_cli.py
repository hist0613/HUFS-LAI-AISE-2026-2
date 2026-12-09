"""Role D TDD: cli.run_cli 전체 흐름, 동의/경고 경계, 예외·복구 연결 테스트."""

import io
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cli
import main
from models import JournalEntry, Plan, ScannedFile


def make_files(*, selected: bool = True) -> list[ScannedFile]:
    return [
        {
            "file_id": "f_0001",
            "rel_path": "보고서.pdf",
            "name": "보고서.pdf",
            "ext": ".pdf",
            "size_bytes": 120,
            "mtime": "2026-11-14T10:30:00Z",
            "selected": selected,
        }
    ]


def make_plan(*, action: str = "symlink", approved: bool = True) -> Plan:
    return {
        "source_root": str(Path("src").resolve()),
        "output_root": str(Path("out").resolve()),
        "files": make_files(selected=True),
        "items": [
            {
                "plan_id": "p_0001",
                "file_id": "f_0001",
                "action": action,  # type: ignore[typeddict-item]
                "target_rel_path": "문서/보고서.pdf",
                "reason": "LLM 분류 예시",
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


class RunCliTests(unittest.TestCase):
    def test_cli_flags_filter_files_before_selection(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            source.mkdir()
            for name, day in (("stale.pdf", 1), ("eligible.PDF", 2), ("notes.md", 2), ("later.pdf", 3)):
                path = source / name
                path.touch()
                stamp = datetime(2026, 12, day, 12).timestamp()
                os.utime(path, (stamp, stamp))
            argv = [
                "main.py",
                "--cli",
                str(source),
                str(root / "output"),
                "--modified-from",
                "2026-12-02",
                "--modified-to",
                "2026-12-02",
                "--extensions",
                ".PDF",
                "txt",
            ]
            with patch("sys.argv", argv), patch("safety.validate_roots"), patch(
                "builtins.input", side_effect=["1", "", "", "done", "q"]
            ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
                self.assertEqual(main.main(), 0)

        output = stdout.getvalue()
        self.assertIn("eligible.PDF", output)
        for name in ("stale.pdf", "notes.md", "later.pdf"):
            self.assertNotIn(name, output)

    def test_cli_accepts_utc_cutoff_with_seconds(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            source.mkdir()
            cutoff = datetime(2026, 12, 8, 17, 30, tzinfo=timezone.utc)
            for name, modified in (("include.pdf", cutoff), ("before.pdf", cutoff - timedelta(seconds=1))):
                path = source / name
                path.touch()
                stamp = modified.timestamp()
                os.utime(path, (stamp, stamp))
            argv = ["main.py", "--cli", str(source), str(root / "output"), "--modified-from", "2026-12-08T17:30:00Z"]
            with patch("sys.argv", argv), patch("safety.validate_roots"), patch(
                "builtins.input", side_effect=["1", "", "", "done", "q"]
            ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
                self.assertEqual(main.main(), 0)

        self.assertIn("include.pdf", stdout.getvalue())
        self.assertNotIn("before.pdf", stdout.getvalue())

    def test_cli_flag_rejects_invalid_date(self):
        for value in ("2026-02-30", "20261202", "2026-12-08T17:30:00", "2026-12-08T17:30Z"):
            argv = ["main.py", "--cli", "src", "out", "--modified-from", value]
            with self.subTest(value=value), patch("sys.argv", argv), patch(
                "sys.stderr", new_callable=io.StringIO
            ) as stderr, self.assertRaises(SystemExit) as error:
                main.main()
            self.assertEqual(error.exception.code, 2)
            self.assertIn("YYYY-MM-DD", stderr.getvalue())

    def test_llm_symlink_happy_path_call_order(self):
        call_order: list[str] = []
        plan = make_plan(approved=False)
        reviewed = make_plan(approved=True)
        request = {"files": make_files(), "output_dirs": ["문서"], "excerpts": []}
        with patch("safety.validate_roots", side_effect=lambda *a: call_order.append("validate_roots")), patch(
            "scanner.scan_files", side_effect=lambda *a, **kw: call_order.append("scan_files") or make_files(selected=False)
        ), patch("cli.select_files", side_effect=lambda f: call_order.append("select_files") or make_files(selected=True)), patch(
            "workflow.create_plan", side_effect=lambda *a, **kw: call_order.append("create_plan") or plan
        ) as mock_create, patch("content.build_llm_request", return_value=request), patch(
            "cli.confirm_llm_request", return_value=True
        ), patch("cli.review_plan", side_effect=lambda p: call_order.append("review_plan") or reviewed), patch(
            "safety.check_symlink_permission", side_effect=lambda *a: call_order.append("check_symlink_permission")
        ), patch(
            "executor.execute_plan",
            side_effect=lambda *a, **kw: call_order.append("execute_plan") or [make_entry("COMMITTED")],
        ) as mock_exec, patch(
            "builtins.input",
            side_effect=["1", "", "", "", "n", "https://example.invalid", "mock-model", "", "/tmp/job.jsonl", "q"],
        ) as mock_input, patch("sys.stdout", new_callable=io.StringIO):
            cli.run_cli("src", "out")

        self.assertEqual(
            call_order,
            [
                "validate_roots",
                "scan_files",
                "select_files",
                "create_plan",
                "review_plan",
                "check_symlink_permission",
                "execute_plan",
            ],
        )
        self.assertFalse(mock_exec.call_args.kwargs["move_confirmed"])
        mock_create.assert_called_once_with(
            str(Path("src").resolve()), str(Path("out").resolve()), make_files(),
            action="symlink", request=request,
            endpoint="https://example.invalid", model="mock-model",
        )
        prompts = " ".join(call.args[0] for call in mock_input.call_args_list)
        self.assertNotIn("분류 방식 선택", prompts)
        self.assertNotIn("규칙", prompts)

    def test_empty_selection_skips_classification_and_execution(self):
        with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files(selected=False)), patch(
            "cli.select_files", return_value=make_files(selected=False)
        ), patch("workflow.create_plan") as mock_create, patch("executor.execute_plan") as mock_exec, patch(
            "builtins.input", side_effect=["1", "", "", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.run_cli("src", "out")
        mock_create.assert_not_called()
        mock_exec.assert_not_called()
        self.assertIn("선택된 파일이 없습니다", stdout.getvalue())

    def test_llm_without_excerpts_and_declined_blocks_create_plan(self):
        req = {"files": make_files(), "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files(selected=False)), patch(
            "cli.select_files", return_value=make_files(selected=True)
        ), patch("content.extract_excerpts") as mock_extract, patch(
            "content.build_llm_request", return_value=req
        ) as mock_build, patch("cli.confirm_llm_request", return_value=False), patch(
            "workflow.create_plan"
        ) as mock_create, patch(
            "builtins.input", side_effect=["1", "", "", "symlink", "n", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO):
            cli.run_cli("src", "out")
        mock_extract.assert_not_called()
        self.assertEqual(mock_build.call_args.args[2], [])
        mock_create.assert_not_called()

    def test_llm_with_excerpts_and_runtime_error_stops_without_execution(self):
        excerpts = [{"file_id": "f_0001", "text": "", "error": "암호 보호됨"}]
        req = {"files": make_files(), "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files(selected=False)), patch(
            "cli.select_files", return_value=make_files(selected=True)
        ), patch("content.extract_excerpts", return_value=excerpts) as mock_extract, patch(
            "content.build_llm_request", return_value=req
        ), patch("cli.confirm_llm_request", return_value=True), patch("cli._write_llm_failure_log"), patch(
            "workflow.create_plan", side_effect=RuntimeError("API 오류")
        ) as mock_create, patch("cli.review_plan") as mock_review, patch(
            "executor.execute_plan"
        ) as mock_exec, patch(
            "builtins.input",
            side_effect=["1", "", "", "symlink", "y", "f_0001", "300", "", "", "q"],
        ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.run_cli("src", "out")
        mock_extract.assert_called_once()
        self.assertIn("암호 보호됨", stdout.getvalue())
        mock_create.assert_called_once()
        self.assertEqual(mock_create.call_args.kwargs["request"], req)
        mock_review.assert_not_called()
        mock_exec.assert_not_called()
        self.assertIn("LLM 분류 실패: API 오류", stdout.getvalue())

    def test_invalid_response_stops_before_review_save_or_execute(self):
        request = {"files": make_files(), "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files()), patch(
            "cli.select_files", return_value=make_files()
        ), patch("cli._prepare_llm_request", return_value=request), patch("cli._write_llm_failure_log"), patch(
            "workflow.create_plan", side_effect=ValueError("잘못된 JSON\x1b[2J")
        ) as mock_create, patch("cli.review_plan") as mock_review, patch(
            "planner.save_plan"
        ) as mock_save, patch("executor.execute_plan") as mock_exec, patch(
            "builtins.input", side_effect=["1", "", "", "symlink", "", "", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.run_cli("src", "out")
        mock_create.assert_called_once()
        mock_review.assert_not_called()
        mock_save.assert_not_called()
        mock_exec.assert_not_called()
        self.assertIn("LLM 분류 실패", stdout.getvalue())
        self.assertNotIn("\x1b", stdout.getvalue())

    def test_move_mode_requires_two_warnings_and_passes_move_confirmed(self):
        reviewed = make_plan(action="move", approved=True)
        request = {"files": make_files(), "output_dirs": [], "excerpts": []}
        # 1차 경고 거절
        with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files(selected=False)), patch(
            "cli.select_files", return_value=make_files(selected=True)
        ), patch("workflow.create_plan") as mock_create, patch(
            "builtins.input", side_effect=["1", "", "", "move", "n", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.run_cli("src", "out")
        mock_create.assert_not_called()
        self.assertIn("되돌리기(롤백)가 불가능", stdout.getvalue())

        # 1차 동의 후 2차 최종 경고 거절
        with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files(selected=False)), patch(
            "cli.select_files", return_value=make_files(selected=True)
        ), patch("cli._prepare_llm_request", return_value=request), patch(
            "workflow.create_plan", return_value=reviewed
        ), patch("cli.review_plan", return_value=reviewed), patch(
            "executor.execute_plan"
        ) as mock_exec, patch(
            "builtins.input", side_effect=["1", "", "", "move", "y", "", "", "", "n", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO):
            cli.run_cli("src", "out")
        mock_exec.assert_not_called()

        # 1차·2차 모두 동의 시 move_confirmed=True
        with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files(selected=False)), patch(
            "cli.select_files", return_value=make_files(selected=True)
        ), patch("cli._prepare_llm_request", return_value=request), patch(
            "workflow.create_plan", return_value=reviewed
        ), patch("cli.review_plan", return_value=reviewed), patch(
            "executor.execute_plan", return_value=[make_entry()]
        ) as mock_exec, patch(
            "builtins.input",
            side_effect=["1", "", "", "move", "y", "", "", "", "y", "/tmp/job.jsonl", "q"],
        ), patch("sys.stdout", new_callable=io.StringIO):
            cli.run_cli("src", "out")
        self.assertTrue(mock_exec.call_args.kwargs["move_confirmed"])

    def test_no_approved_items_skips_execute_plan(self):
        reviewed = make_plan(approved=False)
        request = {"files": make_files(), "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files(selected=False)), patch(
            "cli.select_files", return_value=make_files(selected=True)
        ), patch("cli._prepare_llm_request", return_value=request), patch(
            "workflow.create_plan", return_value=reviewed
        ), patch("cli.review_plan", return_value=reviewed), patch(
            "executor.execute_plan"
        ) as mock_exec, patch(
            "builtins.input", side_effect=["1", "", "", "symlink", "", "", "", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.run_cli("src", "out")
        mock_exec.assert_not_called()
        self.assertIn("승인된 항목이 없어", stdout.getvalue())

    def test_load_plan_calls_prepare_review_before_review_and_execute(self):
        order: list[str] = []
        loaded = make_plan(approved=True)
        prepared = make_plan(approved=False)
        reviewed = make_plan(approved=True)
        with patch("safety.validate_roots"), patch(
            "planner.load_plan", side_effect=lambda p: order.append("load_plan") or loaded
        ), patch("workflow.prepare_review", side_effect=lambda p: order.append("prepare_review") or prepared), patch(
            "cli.review_plan", side_effect=lambda p: order.append("review_plan") or reviewed
        ), patch("safety.check_symlink_permission"), patch(
            "executor.execute_plan", side_effect=lambda *a, **kw: order.append("execute_plan") or [make_entry()]
        ), patch("builtins.input", side_effect=["2", "/tmp/plan.json", "/tmp/job.jsonl", "q"]), patch(
            "sys.stdout", new_callable=io.StringIO
        ):
            cli.run_cli("src", "out")
        self.assertEqual(order, ["load_plan", "prepare_review", "review_plan", "execute_plan"])

    def test_atomic_execution_error_reports_journal_path(self):
        reviewed = make_plan(approved=True)
        journal_abs = str(Path("/tmp/job.jsonl").resolve())
        with patch("safety.validate_roots"), patch("planner.load_plan", return_value=reviewed), patch(
            "workflow.prepare_review", return_value=reviewed
        ), patch("cli.review_plan", return_value=reviewed), patch("safety.check_symlink_permission"), patch(
            "executor.execute_plan", side_effect=OSError("권한 부족")
        ), patch("builtins.input", side_effect=["2", "/tmp/plan.json", "/tmp/job.jsonl", "q"]), patch(
            "sys.stdout", new_callable=io.StringIO
        ) as stdout:
            cli.run_cli("src", "out")
        out = stdout.getvalue()
        self.assertIn(journal_abs, out)
        self.assertIn("함께 커밋", out)
        self.assertNotIn("일부 작업", out)

    def test_resume_job_and_history_rollback_with_conflict(self):
        with patch("safety.validate_roots"), patch("os.path.lexists", return_value=True), patch("planner.load_plan", return_value=make_plan(approved=False)), patch(
            "journal.read_entries", return_value=[make_entry("COMMITTED")]
        ), patch("executor.resume_job", return_value=[make_entry("COMMITTED")]) as mock_resume, patch(
            "builtins.input", side_effect=["3", "/tmp/plan.json", "/tmp/job.jsonl", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO):
            cli.run_cli("src", "out")
        mock_resume.assert_called_once()

        with patch("safety.validate_roots"), patch(
            "journal.read_entries", return_value=[make_entry("COMMITTED")]
        ), patch("executor.rollback_job", return_value=[make_entry("CONFLICT")]) as mock_rollback, patch(
            "builtins.input", side_effect=["4", "/tmp/job.jsonl", "y", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.run_cli("src", "out")
        mock_rollback.assert_called_once()
        self.assertIn("CONFLICT", stdout.getvalue())

    def test_not_implemented_error_handled_gracefully(self):
        with patch("safety.validate_roots"), patch(
            "scanner.scan_files", side_effect=NotImplementedError("TODO: scan_files")
        ), patch("builtins.input", side_effect=["1", "", "", "q"]), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.run_cli("src", "out")
        self.assertIn("TODO: scan_files", stdout.getvalue())

    def test_llm_failure_writes_detailed_error_log(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "logs" / "llm-errors.log"
            detail = {"stage": "parse_llm_response", "raw_response": "not-json", "error": "Expecting value"}
            request = {"files": make_files(selected=True), "output_dirs": [], "excerpts": []}
            with patch("safety.validate_roots"), patch("scanner.scan_files", return_value=make_files()), patch(
                "cli.select_files", return_value=make_files(selected=True)
            ), patch("content.build_llm_request", return_value=request), patch(
                "cli.confirm_llm_request", return_value=True
            ), patch("workflow.create_plan", side_effect=ValueError("잘못된 JSON")), patch(
                "classifier.get_last_failure_detail", return_value=detail
            ), patch("cli._llm_error_log_path", return_value=log_file), patch(
                "builtins.input", side_effect=["1", "", "", "symlink", "n", "", "", "q"]
            ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
                cli.run_cli("src", "out")
            self.assertTrue(log_file.is_file())
            log_text = log_file.read_text(encoding="utf-8")
            self.assertIn("잘못된 JSON", log_text)
            self.assertIn("not-json", log_text)
            self.assertIn(f"상세 오류 로그: {log_file}", stdout.getvalue())

    def test_blank_journal_path_uses_target_directory(self):
        import tempfile
        reviewed = make_plan(approved=True)
        with tempfile.TemporaryDirectory() as tmp:
            reviewed["output_root"] = str(Path(tmp) / "new-target")
            with patch("safety.validate_roots"), patch("planner.load_plan", return_value=reviewed), patch(
                "workflow.prepare_review", return_value=reviewed
            ), patch("cli.review_plan", return_value=reviewed), patch(
                "safety.check_symlink_permission"
            ), patch(
                "executor.execute_plan", return_value=[make_entry("COMMITTED")]
            ) as mock_exec, patch(
                "builtins.input", side_effect=["2", "/tmp/plan.json", "", "q"]
            ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
                cli.run_cli("src", "out")
            auto_journal = Path(mock_exec.call_args.args[1])
            self.assertEqual(auto_journal.parent, Path(tmp))
            self.assertEqual(auto_journal.suffix, ".jsonl")
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertIn(f"실행 기록 자동 저장 경로: {auto_journal}", stdout.getvalue())

    def test_excerpt_numbers_match_the_scan_list_after_partial_selection(self):
        first = make_files(selected=False)[0]
        second = {**first, "file_id": "f_0002", "rel_path": "second.txt", "selected": True}
        third = {**second, "file_id": "f_0003", "rel_path": "third.txt"}
        with patch("builtins.input", side_effect=["1", "2 f_0003"]), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            ids = cli._excerpt_selection([first, second, third])
        self.assertEqual(ids, ["f_0002", "f_0003"])
        self.assertIn("2. second.txt (f_0002)", stdout.getvalue())
        self.assertNotIn(first["rel_path"], stdout.getvalue())

    def test_main_menu_returns_after_completion_invalid_choice_and_error(self):
        with patch("safety.validate_roots"), patch(
            "journal.read_entries", side_effect=[OSError("파일 없음"), [make_entry("COMMITTED")]]
        ), patch(
            "builtins.input", side_effect=["x", "4", "/tmp/missing.jsonl", "4", "/tmp/job.jsonl", "n", "q"]
        ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.run_cli("src", "out")
        out = stdout.getvalue()
        self.assertIn("1, 2, 3, 4, q 중 하나를 입력해주세요", out)
        self.assertIn("작업 중 오류가 발생해 취소했습니다: 파일 없음", out)
        self.assertGreaterEqual(out.count("1) 새로 정리"), 4)


if __name__ == "__main__":
    unittest.main()
