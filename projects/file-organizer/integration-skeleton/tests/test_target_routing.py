"""복수 Target 후보·응답 검증과 기존 계획 연결. 실제 API/실행 모듈은 호출하지 않는다."""

import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import classifier
import target_request
import workflow
from test_contracts import sample_file


class TargetRoutingTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "download"
        self.university = self.root / "대학교"
        self.semester = self.root / "2026-2"
        for path in (self.source, self.university / "기타", self.semester / "신호와시스템"):
            path.mkdir(parents=True)
        self.outputs = [str(self.university), str(self.semester)]
        signal = {**sample_file("f_0002"), "name": "신호와시스템_2주차.pdf", "rel_path": "신호와시스템_2주차.pdf"}
        self.files = [sample_file(), signal, sample_file("f_0003", False)]
        for file in self.files[:2]:
            (self.source / file["name"]).write_bytes(b"original")
        self.request, self.mapping = self.build()
        self.row = {"file_id": "f_0002", "target_id": "t_0002",
                    "target_rel_path": "신호와시스템/신호와시스템_2주차.pdf", "reason": "강의 자료"}

    def build(self, excerpts=None):
        return target_request.build_target_request(str(self.source), self.files, self.outputs, excerpts or [])

    def test_request_exposes_only_selected_metadata_and_target_names(self):
        self.files[0]["private_path"] = str(self.root)
        excerpts = [{"file_id": "f_0002", "text": "허용 본문", "error": None}]
        before = copy.deepcopy(self.files)
        request, mapping = self.build(excerpts)
        self.assertEqual(mapping["t_0002"], str(self.semester))
        self.assertEqual([file["file_id"] for file in request["files"]], ["f_0001", "f_0002"])
        self.assertEqual(request["targets"][1], {"target_id": "t_0002", "name": "2026-2", "output_dirs": ["", "신호와시스템"]})
        self.assertEqual(request["excerpts"], excerpts)
        self.assertNotIn(str(self.root), json.dumps(request, ensure_ascii=False))
        self.assertNotIn("private_path", json.dumps(request))
        self.assertEqual(self.files, before)

    def test_nested_target_owns_its_subtree_without_duplicate_candidates(self):
        nested = self.university / "2026-2"
        (nested / "신호와시스템").mkdir(parents=True)
        self.outputs = [str(self.university), str(nested)]
        request, mapping = self.build()
        self.assertEqual(request["targets"][0]["output_dirs"], ["", "기타"])
        self.assertEqual(request["targets"][1]["output_dirs"], ["", "신호와시스템"])
        invalid = {**self.row, "target_id": "t_0001", "target_rel_path": "2026-2/신호와시스템/a.pdf"}
        with self.assertRaises(ValueError):
            classifier.parse_target_response(json.dumps([invalid]), request)

    def test_llm_selects_target_and_subdirectory_without_approval(self):
        with patch("classifier._call_llm", return_value=json.dumps([self.row])) as call:
            groups = classifier.classify_targets(self.request, endpoint="mock", model="mock")
        instruction, raw = call.call_args.args
        sent = json.loads(raw)
        self.assertIn("target_id", instruction)
        self.assertEqual(sent["targets"], self.request["targets"])
        self.assertNotIn(str(self.source), raw)
        self.assertNotIn("selected", sent["files"][0])
        self.assertEqual(set(groups), {"t_0002"})
        self.assertEqual(groups["t_0002"][0]["target_rel_path"], self.row["target_rel_path"])
        self.assertFalse(groups["t_0002"][0]["approved"])
        self.assertEqual(groups["t_0002"][0]["action"], "symlink")

    def test_invalid_response_and_cross_target_duplicate_ids_are_rejected(self):
        invalid = ["", "{", "null", "{}", json.dumps([{}]), json.dumps([1]),
                   json.dumps([self.row, {**self.row, "target_id": "t_0001", "target_rel_path": "a.pdf"}])]
        for changes in ({"target_id": "unknown"}, {"target_id": 1}, {"file_id": "unknown"},
                        {"file_id": "f_0003"}, {"target_rel_path": "../a.pdf"},
                        {"target_rel_path": "/a.pdf"}, {"target_rel_path": "C:/a.pdf"},
                        {"target_rel_path": "missing/a.pdf"}, {"approved": True}, {"action": "move"}):
            invalid.append(json.dumps([{**self.row, **changes}]))
        invalid.append('[{"file_id":"f_0002","file_id":"f_0001","target_id":"t_0002","target_rel_path":"a.pdf","reason":"x"}]')
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                classifier.parse_target_response(raw, self.request)

    def test_invalid_target_request_blocks_network(self):
        for targets in ([], [self.request["targets"][0]] * 2,
                        [{**self.request["targets"][0], "name": str(self.root)}],
                        [{**self.request["targets"][0], "output_dirs": ["../secret"]}]):
            request = {**self.request, "targets": targets}
            with patch("classifier._call_llm") as call, self.assertRaises(ValueError):
                classifier.classify_targets(request, endpoint="mock", model="mock")
            call.assert_not_called()

    def test_plans_use_correct_roots_conflict_resolution_and_report_unclassified(self):
        existing = self.semester / self.row["target_rel_path"]
        existing.write_bytes(b"existing")
        with patch("safety.validate_roots") as roots, patch("safety.validate_plan") as validate, patch(
            "classifier._call_llm", return_value=json.dumps([self.row])
        ):
            plans, pending = workflow.create_target_plans(str(self.source), self.outputs, self.files, request=self.request, reviewed_targets=self.mapping)
        self.assertEqual(roots.call_count, 2)
        self.assertEqual(validate.call_count, 2)
        self.assertEqual(pending, ["f_0001"])
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0]["output_root"], str(self.semester))
        item = plans[0]["items"][0]
        self.assertEqual(item["target_rel_path"], "신호와시스템/신호와시스템_2주차 (1).pdf")
        self.assertNotIn("target_id", item)
        self.assertFalse(item["approved"])
        self.assertEqual(existing.read_bytes(), b"existing")
        self.assertEqual((self.source / self.files[1]["name"]).read_bytes(), b"original")

    def test_changed_candidates_require_review_again(self):
        (self.semester / "new-folder").mkdir()
        with patch("classifier.classify_targets") as call, self.assertRaises(ValueError):
            workflow.create_target_plans(str(self.source), self.outputs, self.files, request=self.request, reviewed_targets=self.mapping)
        call.assert_not_called()

    def test_empty_result_and_api_failure_do_not_create_fallback_plans(self):
        with patch("safety.validate_roots"), patch("classifier._call_llm", return_value="[]"):
            plans, pending = workflow.create_target_plans(str(self.source), self.outputs, self.files, request=self.request, reviewed_targets=self.mapping)
        self.assertEqual(plans, [])
        self.assertEqual(pending, ["f_0001", "f_0002"])
        with patch("safety.validate_roots"), patch("classifier._call_llm", side_effect=RuntimeError("timeout")):
            with self.assertRaises(RuntimeError):
                workflow.create_target_plans(str(self.source), self.outputs, self.files, request=self.request, reviewed_targets=self.mapping)

    def test_two_targets_produce_separate_standard_plans(self):
        rows = [self.row, {"file_id": "f_0001", "target_id": "t_0001", "target_rel_path": "기타/보고서.pdf", "reason": "자료"}]
        with patch("safety.validate_roots"), patch("safety.validate_plan"), patch(
            "classifier._call_llm", return_value=json.dumps(rows)
        ):
            plans, pending = workflow.create_target_plans(str(self.source), self.outputs, self.files,
                                                        request=self.request, reviewed_targets=self.mapping, action="move")
        self.assertEqual({plan["output_root"] for plan in plans}, set(self.outputs))
        self.assertEqual(pending, [])
        self.assertTrue(all(item["action"] == "move" and not item["approved"] for plan in plans for item in plan["items"]))

    def test_changed_local_target_mapping_blocks_submission(self):
        stale_mapping = {**self.mapping, "t_0002": str(self.university)}
        with patch("classifier.classify_targets") as call, self.assertRaises(ValueError):
            workflow.create_target_plans(str(self.source), self.outputs, self.files,
                                         request=self.request, reviewed_targets=stale_mapping)
        call.assert_not_called()
