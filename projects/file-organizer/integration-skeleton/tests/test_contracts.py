"""연결 계약만 검사한다. Mock 성공은 파일 처리 기능의 완성을 의미하지 않는다."""

import copy
import importlib
import inspect
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import get_type_hints
from unittest.mock import patch

import classifier
import executor
import models
import planner
import scanner
import workflow


def sample_file(file_id: str = "f_0001", selected: bool = True) -> models.ScannedFile:
    return {
        "file_id": file_id,
        "rel_path": "보고서.pdf",
        "name": "보고서.pdf",
        "ext": ".pdf",
        "size_bytes": 12,
        "mtime": "2026-11-22T00:00:00Z",
        "selected": selected,
    }


def sample_plan() -> models.Plan:
    # 가상 문자열 경로이며 실제 파일 시스템에는 접근하지 않는다.
    return {
        "source_root": "C:/Source",
        "output_root": "C:/Output",
        "files": [sample_file()],
        "items": [
            {
                "plan_id": "p_0001",
                "file_id": "f_0001",
                "action": "symlink",
                "target_rel_path": "문서/보고서.pdf",
                "reason": "테스트 전용",
                "approved": True,
            }
        ],
    }


class ContractTests(unittest.TestCase):
    def test_modules_import_and_public_annotations_resolve(self):
        for name in (
            "models",
            "scanner",
            "content",
            "classifier",
            "planner",
            "safety",
            "executor",
            "journal",
            "workflow",
            "cli",
            "gui",
            "main",
        ):
            module = importlib.import_module(name)
            for _, function in inspect.getmembers(module, inspect.isfunction):
                if function.__module__ != name:
                    continue
                hints = get_type_hints(function)
                self.assertIn("return", hints, function.__name__)
                for parameter in inspect.signature(function).parameters:
                    self.assertIn(parameter, hints, function.__name__)

    def test_json_models_and_producer_consumer_types(self):
        plan = sample_plan()
        self.assertEqual(json.loads(json.dumps(plan, ensure_ascii=False)), plan)
        self.assertEqual(set(plan), models.Plan.__required_keys__)
        self.assertEqual(set(plan["files"][0]), models.ScannedFile.__required_keys__)
        self.assertEqual(set(plan["items"][0]), models.PlanItem.__required_keys__)
        import cli
        import planner
        import journal

        self.assertEqual(get_type_hints(scanner.scan_files)["return"], get_type_hints(cli.select_files)["files"])
        self.assertEqual(get_type_hints(cli.select_files)["return"], get_type_hints(workflow.create_plan)["files"])
        self.assertEqual(get_type_hints(classifier.classify_llm)["request"], get_type_hints(workflow.create_plan)["request"])
        self.assertEqual(get_type_hints(classifier.classify_llm)["return"], get_type_hints(models.Plan)["items"])
        self.assertEqual(
            get_type_hints(planner.resolve_conflicts)["return"], get_type_hints(executor.execute_plan)["plan"]
        )
        self.assertEqual(
            get_type_hints(executor.execute_plan)["return"], get_type_hints(journal.read_entries)["return"]
        )

    def test_llm_flow_filters_selection_and_resets_approval(self):
        files = [sample_file(), sample_file("f_0002", False)]
        original = copy.deepcopy(files)
        request = {"files": [files[0]], "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch("safety.validate_plan"), patch(
            "classifier.classify_llm", return_value=sample_plan()["items"]
        ) as llm, patch("planner.resolve_conflicts", side_effect=lambda plan: plan):
            result = workflow.create_plan("C:/Source", "C:/Output", files, request=request, action="move")
        llm.assert_called_once_with(request, endpoint="", model="")
        self.assertEqual(result["files"], [files[0]])
        self.assertEqual(result["items"][0]["action"], "move")
        self.assertFalse(result["items"][0]["approved"])
        self.assertEqual(files, original)

    def test_modified_plan_revalidated_without_mutating_input(self):
        plan = sample_plan()
        original = copy.deepcopy(plan)

        def fake_conflicts(draft):
            self.assertFalse(draft["items"][0]["approved"])
            changed = copy.deepcopy(draft)
            changed["items"][0]["target_rel_path"] = "문서/보고서 (1).pdf"
            return changed

        with patch("safety.validate_plan") as validate, patch("planner.resolve_conflicts", side_effect=fake_conflicts):
            result = workflow.prepare_review(plan)
        self.assertEqual(validate.call_count, 2)
        self.assertEqual(validate.call_args.args[0], result)
        self.assertFalse(result["items"][0]["approved"])
        self.assertEqual(plan, original)

    def test_llm_uses_reviewed_request_and_same_plan_pipeline(self):
        files = [sample_file()]
        files[0]["permissions"] = {"read_only": True}
        files[0]["mtime_ns"] = 1795305600123456700
        request: models.LLMRequest = {"files": [sample_file()], "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch("safety.validate_plan"), patch(
            "classifier.classify_llm", return_value=sample_plan()["items"]
        ) as llm, patch("planner.resolve_conflicts", side_effect=lambda plan: plan) as resolve:
            result = workflow.create_plan(
                "C:/Source", "C:/Output", files, request=request, endpoint="mock", model="mock"
            )
        llm.assert_called_once_with(request, endpoint="mock", model="mock")
        resolve.assert_called_once()
        self.assertFalse(result["items"][0]["approved"])
        self.assertEqual(result["files"][0]["permissions"], {"read_only": True})
        self.assertEqual(result["files"][0]["mtime_ns"], files[0]["mtime_ns"])

    def test_plan_permissions_round_trip_accepts_legacy_and_windows_attributes(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            plan = sample_plan()
            plan["source_root"] = str(root / "source")
            plan["output_root"] = str(root / "output")
            for index, permissions in enumerate((None, {"read_only": True}, {"read_only": False})):
                with self.subTest(permissions=permissions):
                    file = sample_file()
                    if permissions is not None:
                        file["permissions"] = permissions
                        file["mtime_ns"] = 1795305600123456700
                    plan["files"] = [file]
                    path = str(root / f"plan-{index}.json")
                    planner.save_plan(plan, path)
                    self.assertEqual(planner.load_plan(path)["files"], [file])

    def test_changed_selection_blocks_llm_submission(self):
        request = {"files": [sample_file()], "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch("classifier.classify_llm") as llm:
            with self.assertRaises(ValueError):
                workflow.create_plan("C:/Source", "C:/Output", [], request=request)
        llm.assert_not_called()

    def test_llm_failure_is_not_silently_treated_as_success(self):
        files = [sample_file()]
        request = {"files": files, "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch(
            "classifier.classify_llm", side_effect=RuntimeError("API unavailable")
        ), patch("workflow.prepare_review") as review:
            with self.assertRaises(RuntimeError):
                workflow.create_plan("C:/Source", "C:/Output", files, request=request)
        review.assert_not_called()

    def test_missing_request_or_invalid_action_blocks_classification(self):
        files = [sample_file()]
        request = {"files": files, "output_dirs": [], "excerpts": []}
        with patch("safety.validate_roots"), patch("classifier.classify_llm") as llm:
            with self.assertRaises(TypeError):
                workflow.create_plan("C:/Source", "C:/Output", files)
            with self.assertRaises(ValueError):
                workflow.create_plan("C:/Source", "C:/Output", files, request=None)
            with self.assertRaises(ValueError):
                workflow.create_plan("C:/Source", "C:/Output", files, request=request, action="delete")
        llm.assert_not_called()

    def test_llm_response_reaches_real_conflict_planner_without_file_changes(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, output = root / "source", root / "output"
            source.mkdir()
            output.mkdir()
            (source / "보고서.pdf").write_bytes(b"source")
            (output / "보고서.pdf").write_bytes(b"existing")
            files = [sample_file()]
            request = {"files": files, "output_dirs": [], "excerpts": []}
            response = json.dumps([{"file_id": "f_0001", "target_rel_path": "보고서.pdf", "reason": "샘플"}])
            with patch("safety.validate_roots"), patch("safety.validate_plan") as validate, patch(
                "classifier._call_llm", return_value=response
            ), patch("planner.resolve_conflicts", wraps=planner.resolve_conflicts) as resolve:
                result = workflow.create_plan(str(source), str(output), files, request=request)
            resolve.assert_called_once()
            self.assertEqual(validate.call_count, 2)
            self.assertEqual(validate.call_args_list[0].args[0]["items"][0]["target_rel_path"], "보고서.pdf")
            self.assertEqual(validate.call_args_list[1].args[0], result)
            self.assertEqual(result["items"][0]["target_rel_path"], "보고서 (1).pdf")
            self.assertEqual(result["items"][0]["action"], "symlink")
            self.assertFalse(result["items"][0]["approved"])
            self.assertEqual((source / "보고서.pdf").read_bytes(), b"source")
            self.assertEqual((output / "보고서.pdf").read_bytes(), b"existing")
            self.assertEqual(list(output.iterdir()), [output / "보고서.pdf"])

    def test_invalid_paths_cannot_reach_transaction_or_claim_success(self):
        plan = sample_plan()
        plan["source_root"] = "relative/source"
        with patch("txf.transaction", side_effect=AssertionError("must not start transaction")):
            for function, args in (
                (executor.execute_plan, (plan, "C:/Output/job.jsonl")),
                (executor.resume_job, (plan, "C:/Output/job.jsonl")),
                (executor.rollback_job, ("relative/job.jsonl",)),
            ):
                with self.subTest(function=function.__name__), self.assertRaises(ValueError):
                    function(*args)


if __name__ == "__main__":
    unittest.main()
