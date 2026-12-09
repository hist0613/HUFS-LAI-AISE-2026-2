"""실제 사용자 파일과 다른 팀 모듈에 의존하지 않는 planner 테스트."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import planner
from models import Plan


class PlannerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "원본"
        self.output = self.root / "결과"
        self.source.mkdir()
        self.output.mkdir()
        self.saved = self.root / "정리 계획.json"

    def plan(self, *targets: str) -> Plan:
        plan: Plan = {"source_root": str(self.source), "output_root": str(self.output),
                      "files": [], "items": []}
        for index, target in enumerate(targets, 1):
            name = target.split("/")[-1]
            file_id = f"f{index}"
            plan["files"].append({
                "file_id": file_id, "rel_path": f"원본{index}/{name}", "name": name,
                "ext": Path(name).suffix.lower(), "size_bytes": 10,
                "mtime": "2026-11-22T12:34:56Z", "selected": True,
            })
            plan["items"].append({
                "file_id": file_id, "plan_id": f"p{index}", "action": "symlink",
                "target_rel_path": target, "reason": "검토용", "approved": True,
            })
        return plan

    def paths(self, *targets: str) -> list[str]:
        result = planner.resolve_conflicts(self.plan(*targets))
        return [item["target_rel_path"] for item in result["items"]]

    def link(self, link: Path, target: Path, directory: bool = False) -> None:
        try:
            link.symlink_to(target, target_is_directory=directory)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"심링크를 생성할 수 없는 환경: {error}")

    def test_no_collision_resets_approval_and_copies_nested_data(self):
        plan = self.plan("과제/보고서.pdf")
        before = deepcopy(plan)
        result = planner.resolve_conflicts(plan)
        self.assertEqual(result["items"][0]["target_rel_path"], "과제/보고서.pdf")
        self.assertIs(result["items"][0]["approved"], False)
        result["files"][0]["name"] = "다른 파일"
        self.assertEqual(plan, before)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_missing_output_root_is_not_created(self):
        self.output.rmdir()
        self.assertEqual(self.paths("가/나/다"), ["가/나/다"])
        self.assertFalse(self.output.exists())

    def test_existing_files_and_consecutive_numbers(self):
        for name in ("보고서.pdf", "보고서 (1).pdf"):
            (self.output / name).write_text("기존", encoding="utf-8")
        self.assertEqual(self.paths("보고서.pdf", "보고서.pdf"), ["보고서 (2).pdf", "보고서 (3).pdf"])
        self.assertEqual(len(list(self.output.iterdir())), 2)
        self.assertEqual((self.output / "보고서.pdf").read_text(encoding="utf-8"), "기존")

    def test_different_sources_same_destination_and_stable_ids(self):
        plan = self.plan("A/메모.txt", "A/메모.txt", "B/메모.txt")
        before = deepcopy(plan)
        result = planner.resolve_conflicts(plan)
        self.assertEqual(plan, before)
        self.assertEqual(result, planner.resolve_conflicts(plan))
        self.assertEqual(result, planner.resolve_conflicts(result))
        self.assertEqual([(i["plan_id"], i["file_id"], i["target_rel_path"]) for i in result["items"]],
                         [("p1", "f1", "A/메모.txt"), ("p2", "f2", "A/메모 (1).txt"),
                          ("p3", "f3", "B/메모.txt")])
        self.assertTrue(all(i["approved"] is False for i in result["items"]))

    def test_extensionless_compound_and_numbered_names(self):
        for name, expected in [
            ("README", "README (1)"), (".env", ".env (1)"),
            ("data.tar.gz", "data (1).tar.gz"), ("문서 (7).pdf", "문서 (8).pdf"),
            ("data (2).tar.gz", "data (3).tar.gz"), ("v1.2 (5).tar.gz", "v1.2 (6).tar.gz"),
            ("초안 (최종).txt", "초안 (최종) (1).txt"),
        ]:
            with self.subTest(name=name):
                self.assertEqual(self.paths(name, name), [name, expected])

    def test_generated_names_avoid_later_requests_and_parent_directories(self):
        self.assertEqual(self.paths("x", "x", "x (1)", "x (2)/child"),
                         ["x", "x (3)", "x (1)", "x (2)/child"])

    def test_numbered_request_does_not_skip_lower_free_number(self):
        self.assertEqual(self.paths("x (7)", "x (7)", "x", "x"), ["x (7)", "x (8)", "x", "x (1)"])

    def test_case_insensitive_file_and_parent_policy(self):
        (self.output / "Docs").mkdir()
        (self.output / "Docs" / "REPORT.PDF").touch()
        self.assertEqual(self.paths("docs/report.pdf", "DOCS/Report.PDF"),
                         ["docs/report (1).pdf", "DOCS/Report (2).PDF"])

    def test_broken_link_occupies_name(self):
        link = self.output / "깨짐.txt"
        self.link(link, self.root / "사라짐")
        self.assertFalse(link.exists())
        self.assertEqual(self.paths("깨짐.txt"), ["깨짐 (1).txt"])
        self.assertTrue(link.is_symlink())

    def test_directory_as_final_name_can_be_renamed(self):
        (self.output / "data").mkdir()
        self.assertEqual(self.paths("data"), ["data (1)"])

    def test_existing_file_blocks_parent_or_root(self):
        (self.output / "data").touch()
        with self.assertRaises(ValueError):
            self.paths("DATA/하위/a.txt")
        self.output /= "data"
        with self.assertRaises(ValueError):
            self.paths("a.txt")

    def test_broken_link_blocks_parent(self):
        self.link(self.output / "link", self.root / "없음", directory=True)
        with self.assertRaises(ValueError):
            self.paths("link/a.txt")

    def test_plan_file_directory_conflict_in_both_orders(self):
        for targets in [("a", "A/b/c"), ("A/b/c", "a")]:
            with self.subTest(targets=targets), self.assertRaisesRegex(ValueError, "디렉터리"):
                self.paths(*targets)

    def test_permission_error_is_not_treated_as_empty(self):
        with patch.object(Path, "iterdir", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.paths("a.txt")

    def test_utf8_round_trip_keeps_saved_values_but_resets_loaded_approval(self):
        plan = self.plan("학교/음성 과제.pdf", "자료/복습.txt")
        for item in plan["items"]:
            item["action"] = "move"
        before = deepcopy(plan)
        self.assertIsNone(planner.save_plan(plan, str(self.saved)))
        raw = self.saved.read_bytes().decode("utf-8")
        self.assertIn("학교/음성 과제.pdf", raw)
        self.assertEqual(json.loads(raw), before)
        loaded = planner.load_plan(str(self.saved))
        self.assertEqual(plan, before)
        for item in before["items"]:
            item["approved"] = False
        self.assertEqual(loaded, before)

    def test_load_defers_name_changes_to_review(self):
        plan = self.plan("a", "a")
        planner.save_plan(plan, str(self.saved))
        (self.output / "a").touch()
        loaded = planner.load_plan(str(self.saved))
        self.assertEqual([i["target_rel_path"] for i in loaded["items"]], ["a", "a"])
        self.assertEqual(planner.resolve_conflicts(loaded)["items"][0]["target_rel_path"], "a (1)")

    def test_empty_plan_and_selected_file_without_item(self):
        for plan in (self.plan(), self.plan("a")):
            plan["items"] = []
            self.saved.write_text(json.dumps(plan), encoding="utf-8")
            self.assertEqual(planner.load_plan(str(self.saved)), plan)
            self.assertEqual(planner.resolve_conflicts(plan), plan)

    def test_duplicate_keys_invalid_utf8_and_damaged_json(self):
        valid = json.dumps(self.plan())
        duplicate = valid.replace('"items":', '"items": [], "items":')
        for raw in (b"", b"{", b"[]", b"null", b"\xff", duplicate.encode(), b"[" * 2000):
            with self.subTest(raw=raw[:30]), self.assertRaises(ValueError):
                self.saved.write_bytes(raw)
                planner.load_plan(str(self.saved))

    def assert_invalid(self, data):
        self.saved.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            planner.load_plan(str(self.saved))

    def test_missing_extra_and_wrong_types_at_all_three_levels(self):
        for group in (None, "files", "items"):
            plan = self.plan("a.pdf")
            record = plan if group is None else plan[group][0]
            for key in list(record):
                with self.subTest(group=group, key=key):
                    original = record.pop(key)
                    self.assert_invalid(plan)
                    record[key] = []
                    if key not in ("files", "items"):
                        self.assert_invalid(plan)
                    record[key] = None
                    self.assert_invalid(plan)
                    record[key] = original
            record["unexpected"] = True
            self.assert_invalid(plan)

    def test_duplicate_unknown_and_unselected_ids(self):
        for group, key, value in [
            ("files", "file_id", "f1"), ("files", "selected", False), ("files", "file_id", ""),
            ("items", "plan_id", "p1"), ("items", "plan_id", " "), ("items", "file_id", "f1"),
            ("items", "file_id", "unknown"), ("items", "action", "delete"), ("items", "action", "move"),
        ]:
            with self.subTest(group=group, key=key, value=value):
                plan = self.plan("a", "b")
                plan[group][1][key] = value
                self.assert_invalid(plan)

    def test_bad_metadata_and_flags(self):
        for key, value in [
            ("size_bytes", True), ("size_bytes", -1), ("selected", 1), ("ext", ".PDF"),
            ("ext", "pdf"), ("ext", ".txt"), ("name", "other.pdf"), ("mtime", "2026-02-30T00:00:00Z"),
            ("mtime", "2026-01-01T00:00:00"), ("mtime", "2026-01-01T00:00:00+09:00"),
        ]:
            with self.subTest(key=key, value=value):
                plan = self.plan("a.pdf")
                plan["files"][0][key] = value
                self.assert_invalid(plan)
        plan = self.plan("a.pdf")
        plan["items"][0]["approved"] = 1
        self.assert_invalid(plan)

    def test_invalid_relative_paths_in_files_and_items(self):
        for value in ("", " ", ".", "../a", "a/../b", "/a", "D:a", "D:/a", "a//b", "a/",
                      "a/./b", "a\x00b", r"\\host\share\a", r"dir\a"):
            for group, key in (("files", "rel_path"), ("items", "target_rel_path")):
                with self.subTest(value=value, group=group):
                    plan = self.plan("a")
                    plan[group][0][key] = value
                    self.assert_invalid(plan)
                    with self.assertRaises(ValueError):
                        planner.resolve_conflicts(plan)

    def test_path_and_io_errors(self):
        for field in ("source_root", "output_root"):
            plan = self.plan()
            plan[field] = "relative"
            self.assert_invalid(plan)
        with self.assertRaises(ValueError):
            planner.save_plan(self.plan(), "relative.json")
        with self.assertRaises(ValueError):
            planner.load_plan("relative.json")
        with self.assertRaises(FileNotFoundError):
            planner.save_plan(self.plan(), str(self.root / "missing" / "plan.json"))
        self.assertFalse((self.root / "missing").exists())
        with self.assertRaises(FileNotFoundError):
            planner.load_plan(str(self.root / "absent.json"))

    def test_refuse_overwrite_and_source_storage(self):
        self.saved.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            planner.save_plan(self.plan(), str(self.saved))
        self.assertEqual(self.saved.read_bytes(), b"keep")
        location = self.source / "plan.json"
        with self.assertRaises(ValueError):
            planner.save_plan(self.plan(), str(location))
        self.assertFalse(location.exists())
        location.write_text(json.dumps(self.plan()), encoding="utf-8")
        with self.assertRaises(ValueError):
            planner.load_plan(str(location))

    def test_symlink_parent_into_source_is_blocked(self):
        alias = self.root / "alias"
        self.link(alias, self.source, directory=True)
        with self.assertRaises(ValueError):
            planner.save_plan(self.plan(), str(alias / "plan.json"))
        self.assertFalse((self.source / "plan.json").exists())

    def test_existing_symlink_save_does_not_overwrite_target(self):
        target = self.root / "기존.json"
        target.write_bytes(b"keep")
        self.link(self.saved, target)
        with self.assertRaises(FileExistsError):
            planner.save_plan(self.plan(), str(self.saved))
        self.assertEqual(target.read_bytes(), b"keep")

    def test_invalid_encoding_does_not_leave_empty_file(self):
        plan = self.plan("a")
        plan["items"][0]["reason"] = "\ud800"
        with self.assertRaises(ValueError):
            planner.save_plan(plan, str(self.saved))
        self.assertFalse(self.saved.exists())

    def test_invalid_plan_does_not_create_json(self):
        plan = self.plan("a")
        plan["items"][0]["action"] = "delete"
        with self.assertRaises(ValueError):
            planner.save_plan(plan, str(self.saved))
        self.assertFalse(self.saved.exists())


if __name__ == "__main__":
    unittest.main()
