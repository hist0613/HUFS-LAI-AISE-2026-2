"""Role D TDD: cli.review_plan 전후 비교, 목적지 수정, 승인/취소, 명령 파싱 테스트."""

import copy
import io
import unittest
from unittest.mock import patch

import cli
from models import Plan


def make_plan(*, action: str = "symlink", approved: bool = False) -> Plan:
    return {
        "source_root": "/tmp/source",
        "output_root": "/tmp/output",
        "files": [
            {
                "file_id": "f_0001",
                "rel_path": "프로젝트A/보고서.pdf",
                "name": "보고서.pdf",
                "ext": ".pdf",
                "size_bytes": 100,
                "mtime": "2026-11-14T10:30:00Z",
                "selected": True,
            },
            {
                "file_id": "f_0002",
                "rel_path": "사진.jpg",
                "name": "사진.jpg",
                "ext": ".jpg",
                "size_bytes": 200,
                "mtime": "2026-11-14T10:30:00Z",
                "selected": True,
            },
        ],
        "items": [
            {
                "plan_id": "p_0001",
                "file_id": "f_0001",
                "action": action,  # type: ignore[typeddict-item]
                "target_rel_path": "문서/보고서 (1).pdf",
                "reason": "확장자 규칙",
                "approved": approved,
            },
            {
                "plan_id": "p_0002",
                "file_id": "f_0002",
                "action": action,  # type: ignore[typeddict-item]
                "target_rel_path": "이미지/사진.jpg",
                "reason": "확장자 규칙",
                "approved": approved,
            },
        ],
    }


class ReviewPlanTests(unittest.TestCase):
    def test_empty_items_prints_notice_without_prompt_and_preserves_input(self):
        plan: Plan = {**make_plan(), "items": []}
        original = copy.deepcopy(plan)
        with patch("builtins.input") as mock_input, patch("sys.stdout", new_callable=io.StringIO) as stdout:
            result = cli.review_plan(plan)
        mock_input.assert_not_called()
        self.assertIn("없습니다", stdout.getvalue())
        self.assertEqual(result["items"], [])
        self.assertIsNot(result, plan)
        self.assertEqual(plan, original)

    def test_preview_shows_diff_rename_badge_and_sanitizes_control_chars(self):
        plan = make_plan(action="move")
        plan["files"][0]["rel_path"] = "폴더/\x1b[31m원본\r.pdf"
        plan["items"][0]["target_rel_path"] = "문서/변경\x1b[2J.pdf"
        plan["items"][0]["reason"] = "사유\r\x00테스트"
        with patch("builtins.input", return_value="done"), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.review_plan(plan)
        out = stdout.getvalue()
        for raw_ctrl in ("\x1b", "\r", "\x00"):
            self.assertNotIn(raw_ctrl, out)
        for expected in ("p_0001", "->", "문서/변경", "move", "[이름 변경]", "사유"):
            self.assertIn(expected, out)

    def test_loaded_plan_shows_full_roots_and_each_unclassified_file(self):
        plan = make_plan()
        plan["items"].pop()
        with patch("builtins.input", return_value="done"), patch("sys.stdout", new_callable=io.StringIO) as stdout:
            cli.review_plan(plan)
        for value in (plan["source_root"], plan["output_root"], "[분류 보류] 사진.jpg"):
            self.assertIn(value, stdout.getvalue())

    def test_approve_disapprove_single_and_all_then_done(self):
        plan = make_plan(approved=True)
        original = copy.deepcopy(plan)
        with patch("builtins.input", side_effect=["a 1", "a all", "d 2", "done"]), patch(
            "sys.stdout", new_callable=io.StringIO
        ):
            result = cli.review_plan(plan)
        self.assertTrue(result["items"][0]["approved"])
        self.assertFalse(result["items"][1]["approved"])
        self.assertEqual(plan, original)

    def test_cancel_and_interrupt_reset_all_approvals(self):
        for trigger in ("cancel", EOFError(), KeyboardInterrupt()):
            with self.subTest(trigger=repr(trigger)):
                plan = make_plan()
                side_effect = ["a all", trigger]
                with patch("builtins.input", side_effect=side_effect), patch("sys.stdout", new_callable=io.StringIO):
                    result = cli.review_plan(plan)
                self.assertEqual([item["approved"] for item in result["items"]], [False, False])

    def test_edit_calls_prepare_review_resets_approvals_and_supports_spaces(self):
        plan = make_plan()

        def fake_prepare_review(candidate: Plan) -> Plan:
            updated = copy.deepcopy(candidate)
            for item in updated["items"]:
                item["approved"] = False
            return updated

        with patch("workflow.prepare_review", side_effect=fake_prepare_review) as mock_prepare, patch(
            "builtins.input",
            side_effect=["a 1", "e 1 문서/새 보고서.pdf", "done"],
        ), patch("sys.stdout", new_callable=io.StringIO):
            result = cli.review_plan(plan)
        mock_prepare.assert_called_once()
        self.assertEqual(result["items"][0]["target_rel_path"], "문서/새 보고서.pdf")
        self.assertEqual([item["approved"] for item in result["items"]], [False, False])

        with patch("workflow.prepare_review", side_effect=fake_prepare_review), patch(
            "builtins.input",
            side_effect=["a 1", "e 1 문서/새 보고서.pdf", "a 1", "done"],
        ), patch("sys.stdout", new_callable=io.StringIO):
            reapproved = cli.review_plan(plan)
        self.assertEqual(reapproved["items"][0]["target_rel_path"], "문서/새 보고서.pdf")
        self.assertEqual([item["approved"] for item in reapproved["items"]], [True, False])

    def test_edit_validation_error_keeps_previous_plan(self):
        plan = make_plan()
        for err in (ValueError("상위 경로 금지"), NotImplementedError("TODO: prepare_review")):
            with self.subTest(err=type(err).__name__):
                with patch("workflow.prepare_review", side_effect=err), patch(
                    "builtins.input",
                    side_effect=["a 1", "e 1 ../bad.pdf", "done"],
                ), patch("sys.stdout", new_callable=io.StringIO) as stdout:
                    result = cli.review_plan(plan)
                self.assertIn(str(err), stdout.getvalue())
                self.assertEqual(result["items"][0]["target_rel_path"], "문서/보고서 (1).pdf")
                self.assertTrue(result["items"][0]["approved"])

    def test_invalid_commands_and_arguments_print_usage_and_continue(self):
        bad_inputs = [
            "",
            "unknown",
            "a abc",
            "d xyz",
            "e foo bar.pdf",
            "a 0",
            "a 3",
            "d -1",
            "e 5 x.pdf",
            "a",
            "a 1 2",
            "d",
            "d 1 2",
            "e",
            "e 1",
            "done 1",
            "cancel now",
        ]
        with patch("builtins.input", side_effect=[*bad_inputs, "a 1", "done"]), patch(
            "sys.stdout", new_callable=io.StringIO
        ) as stdout:
            result = cli.review_plan(make_plan())
        out = stdout.getvalue()
        self.assertGreaterEqual(out.count("명령어 형식"), len(bad_inputs))
        self.assertEqual([item["approved"] for item in result["items"]], [True, False])

    def test_invalid_plan_structure_raises_value_error(self):
        for bad_plan in (None, {"items": []}, {"files": []}, {"files": [], "items": "bad"}):
            with self.subTest(bad_plan=bad_plan):
                with patch("builtins.input") as mock_input:
                    with self.assertRaises(ValueError):
                        cli.review_plan(bad_plan)  # type: ignore[arg-type]
                mock_input.assert_not_called()

    def test_approve_and_disapprove_reprint_updated_status(self):
        with patch("builtins.input", side_effect=["a 1", "d 1", "a all", "done"]), patch(
            "sys.stdout", new_callable=io.StringIO
        ) as stdout:
            result = cli.review_plan(make_plan())
        out = stdout.getvalue()
        self.assertGreaterEqual(out.count("[정리 계획 검토]"), 4)
        self.assertIn("[x] (p_0001)", out)
        self.assertTrue(all(item["approved"] for item in result["items"]))


if __name__ == "__main__":
    unittest.main()
