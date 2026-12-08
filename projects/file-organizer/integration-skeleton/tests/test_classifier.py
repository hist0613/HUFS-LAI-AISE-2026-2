"""분류기 독립 테스트. 디스크, planner, 실제 추론 엔진을 사용하지 않는다."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch

import classifier
from models import LLMRequest, PlanItem, Rule, ScannedFile


def sample(file_id: str = "f1", name: str = "보고서.pdf", selected: bool = True) -> ScannedFile:
    return {"file_id": file_id, "name": name, "rel_path": f"수업/{name}",
            "ext": ".pdf" if name.endswith(".pdf") else ".txt",
            "size_bytes": 123, "mtime": "2026-01-31T23:59:59Z", "selected": selected}


PDF: Rule = {"field": "ext", "value": ".pdf", "target_dir": "문서/PDF"}
ROW = {"file_id": "f1", "target_rel_path": "문서/보고서.pdf", "reason": "보고서"}
NOTE = {"file_id": "f2", "target_rel_path": "메모/노트.txt", "reason": "필기"}
ARGS = {"endpoint": "mock", "model": "test"}


class RuleTests(unittest.TestCase):
    def test_selection_priority_order_and_no_mutation(self):
        files = [sample(), sample("f2", "노트.txt"), sample("f3", selected=False),
                 sample("f4", "다른.txt")]
        rules = [PDF.copy(), {"field": "name_contains", "value": "보고", "target_dir": "."},
                 {"field": "name_contains", "value": "노트", "target_dir": "."}]
        before = deepcopy((files, rules))
        items = classifier.classify_rules(files, rules)
        self.assertEqual((files, rules), before)
        self.assertEqual([(i["plan_id"], i["file_id"], i["target_rel_path"]) for i in items],
                         [("p_0001", "f1", "문서/PDF/보고서.pdf"), ("p_0002", "f2", "노트.txt")])
        for item in items:
            self.assertEqual(set(item), PlanItem.__required_keys__)
            self.assertEqual(item["action"], "symlink")
            self.assertIs(item["approved"], False)
            self.assertTrue(item["reason"])

    def test_year_and_month_check_both_components(self):
        files = [sample(), dict(sample("f2"), mtime="2026-02-01T00:00:00Z"),
                 dict(sample("f3"), mtime="2025-01-01T00:00:00Z")]
        rules = [{"field": "modified_month", "value": "2026-01", "target_dir": "1월"},
                 {"field": "modified_year", "value": "2026", "target_dir": "올해"}]
        items = classifier.classify_rules(files, rules)
        self.assertEqual([i["target_rel_path"] for i in items], ["1월/보고서.pdf", "올해/보고서.pdf"])

    def test_no_match_or_empty_input(self):
        self.assertEqual(classifier.classify_rules([sample()], []), [])
        self.assertEqual(classifier.classify_rules([], [PDF]), [])
        self.assertEqual(classifier.classify_rules([sample("f2", "노트.txt")], [PDF]), [])

    def test_invalid_rule_even_without_files_or_after_first_match(self):
        for rule in (None, {}, dict(PDF, extra=True), dict(PDF, field="date"),
                     dict(PDF, value=2026), dict(PDF, target_dir=None),
                     dict(PDF, field="name_contains", value="  ")):
            for files in ([], [sample()]):
                with self.subTest(rule=rule, files=files), self.assertRaises(ValueError):
                    classifier.classify_rules(files, [PDF, rule])

    def test_validation_precedes_file_iteration(self):
        with patch("classifier._selected_files", side_effect=AssertionError("파일 접근")):
            with self.assertRaises(ValueError):
                classifier.classify_rules([sample()], [PDF, dict(PDF, value="pdf")])

    def test_bad_formats(self):
        bad = {"ext": ["", ".", "pdf", "..pdf", ".PDF", ".p df", ".a/b", ".a\\b", ".*", ".a.b"],
               "modified_year": ["26", "0000", "20260", "２０２６", "2026-01"],
               "modified_month": ["2026", "2026-1", "0000-01", "2026-00", "2026-13", "2026-01-01"]}
        for field, values in bad.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    classifier.classify_rules([], [dict(PDF, field=field, value=value)])

    def test_bad_target_dir_or_filename(self):
        for path in ("", "..", "a/../b", "C:docs", "/tmp", r"a\b", "a//b"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                classifier.classify_rules([], [dict(PDF, target_dir=path)])
        with self.assertRaises(ValueError):
            classifier.classify_rules([sample(name="../보고서.pdf")], [PDF])

    def test_ambiguous_source_id(self):
        for selected in (True, False):
            with self.subTest(selected=selected), self.assertRaises(ValueError):
                classifier.classify_rules([sample(), sample(selected=selected)], [PDF])


class ResponseTests(unittest.TestCase):
    def setUp(self):
        self.files = [sample(), sample("f2", "노트.txt"), sample("f3", selected=False)]

    def test_valid_items_and_empty_array(self):
        before = deepcopy(self.files)
        items = classifier.parse_llm_response(json.dumps([NOTE, ROW]), self.files)
        self.assertEqual(items, [dict(NOTE, plan_id="p_0001", action="symlink", approved=False),
                                 dict(ROW, plan_id="p_0002", action="symlink", approved=False)])
        self.assertEqual(self.files, before)
        self.assertEqual(classifier.parse_llm_response("[]", self.files), [])

    def test_bad_json_or_outer_type(self):
        for raw in (None, b"[]", "", "[", "[] text", "null", "{}", "[1]", "[[]]",
                    '[{"file_id":"x","file_id":"f1","target_rel_path":"a","reason":"ok"}]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                classifier.parse_llm_response(raw, self.files)

    def test_missing_or_wrong_type_for_each_field(self):
        for key in ROW:
            missing = ROW.copy()
            del missing[key]
            for row in [missing] + [dict(ROW, **{key: v}) for v in (None, 1, True, [], {})]:
                with self.subTest(row=row), self.assertRaises(ValueError):
                    classifier.parse_llm_response(json.dumps([row]), self.files)

    def test_extra_fields_even_if_values_look_safe(self):
        for key, value in (("action", "move"), ("approved", False), ("plan_id", "p_9999"), ("x", 0)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                classifier.parse_llm_response(json.dumps([dict(ROW, **{key: value})]), self.files)

    def test_unknown_unselected_duplicate_or_empty_id_rejects_whole_array(self):
        for file_id in ("unknown", "f3", "f1", ""):
            with self.subTest(file_id=file_id), self.assertRaises(ValueError):
                classifier.parse_llm_response(json.dumps([ROW, dict(ROW, file_id=file_id)]), self.files)

    def test_cross_platform_paths(self):
        paths = ("", "   ", ".", "..", "/a", "C:/x", "c:x", r"D:\x", r"\\server\share\x",
                 "//server/share/x", r"\x", "../a", "a/../b", "a/..", r"a\..\b", "a/.. /b",
                 "a/./b", "a//b", "a/", "a/D:x", "a\x00b")
        for path in paths:
            with self.subTest(path=path), self.assertRaises(ValueError):
                classifier.parse_llm_response(json.dumps([dict(ROW, target_rel_path=path)]), self.files)


class LLMTests(unittest.TestCase):
    def setUp(self):
        self.request: LLMRequest = {
            "files": [sample(), sample("f2", "노트.txt"), sample("f3", selected=False)],
            "output_dirs": ["문서", "문서/PDF"],
            "excerpts": [{"file_id": "f1", "text": "보고서 내용", "error": None},
                         {"file_id": "f2", "text": "강의 내용", "error": None},
                         {"file_id": "f3", "text": "미선택", "error": None},
                         {"file_id": "f4", "text": "알 수 없음", "error": None},
                         {"file_id": "f2", "text": "실패", "error": "추출 오류"}],
        }

    def test_real_engine_is_explicitly_unimplemented(self):
        with self.assertRaises(NotImplementedError):
            classifier.classify_llm(self.request, **ARGS)

    def test_prompt_metadata_and_excerpt_filter(self):
        before = deepcopy(self.request)
        with patch("classifier._call_llm", return_value=json.dumps([ROW])) as call:
            result = classifier.classify_llm(self.request, **ARGS)
        instructions, raw = call.call_args.args
        self.assertIn("target_rel_path", instructions)
        self.assertNotIn("강의 내용", instructions)
        self.assertEqual(call.call_args.kwargs, ARGS)
        data = json.loads(raw)
        self.assertEqual(data["files"], [{k: v for k, v in f.items() if k != "selected"}
                                         for f in self.request["files"][:2]])
        self.assertEqual(data["output_dirs"], self.request["output_dirs"])
        self.assertEqual(data["excerpts"], [{"file_id": "f1", "text": "보고서 내용"},
                                           {"file_id": "f2", "text": "강의 내용"}])
        self.assertEqual(result[0]["target_rel_path"], ROW["target_rel_path"])
        self.assertEqual(self.request, before)

    def test_no_excerpt_consent_or_extra_metadata(self):
        request = {"files": [dict(sample(), source_root="C:/private")],
                   "output_dirs": [], "excerpts": []}
        with patch("classifier._call_llm", return_value=json.dumps([ROW])) as call:
            classifier.classify_llm(request, **ARGS)
        data = json.loads(call.call_args.args[1])
        self.assertEqual(data["excerpts"], [])
        self.assertNotIn("source_root", data["files"][0])

    def test_absolute_metadata_blocked_before_call(self):
        for key in ("rel_path", "name", "output_dirs"):
            request = deepcopy(self.request)
            if key == "output_dirs":
                request[key] = ["C:/private"]
            else:
                request["files"][0][key] = "/private/a.pdf"
            with self.subTest(key=key), patch("classifier._call_llm") as call:
                with self.assertRaises(ValueError):
                    classifier.classify_llm(request, **ARGS)
                call.assert_not_called()

    def test_hybrid_only_sends_remaining_files_and_renumbers(self):
        before = deepcopy(self.request)
        with patch("classifier._call_llm", return_value=json.dumps([NOTE])) as call:
            result = classifier.classify_hybrid(self.request, [PDF], **ARGS)
        data = json.loads(call.call_args.args[1])
        self.assertEqual([f["file_id"] for f in data["files"]], ["f2"])
        self.assertEqual(data["excerpts"], [{"file_id": "f2", "text": "강의 내용"}])
        self.assertEqual([(i["file_id"], i["plan_id"]) for i in result],
                         [("f1", "p_0001"), ("f2", "p_0002")])
        self.assertEqual(self.request, before)

    def test_hybrid_rejects_rule_id_and_propagates_engine_errors(self):
        with patch("classifier._call_llm", return_value=json.dumps([ROW])):
            with self.assertRaises(ValueError):
                classifier.classify_hybrid(self.request, [PDF], **ARGS)
        with patch("classifier._call_llm", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                classifier.classify_hybrid(self.request, [PDF], **ARGS)

    def test_hybrid_checks_even_mocked_llm_items(self):
        item = dict(NOTE, plan_id="p_0001", action="symlink", approved=False)
        with patch("classifier.classify_llm", return_value=[item, item]) as classify:
            with self.assertRaises(ValueError):
                classifier.classify_hybrid(self.request, [PDF], **ARGS)
        subset = classify.call_args.args[0]
        self.assertEqual(subset["files"], self.request["files"][1:2])
        self.assertEqual(subset["excerpts"], self.request["excerpts"][1:2])

    def test_no_inference_when_no_work_remains(self):
        with patch("classifier._call_llm") as call:
            self.request["files"] = [sample()]
            self.assertEqual(len(classifier.classify_hybrid(self.request, [PDF], **ARGS)), 1)
            self.request["files"] = []
            self.assertEqual(classifier.classify_llm(self.request, **ARGS), [])
            self.assertEqual(classifier.classify_hybrid(self.request, [], **ARGS), [])
            call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
