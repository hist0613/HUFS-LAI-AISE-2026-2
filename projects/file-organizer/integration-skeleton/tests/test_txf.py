"""실제 Windows 임시 NTFS 폴더에서 C 담당 경로를 검증한다."""

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import executor
import journal
import safety
import scanner


class PathRules(unittest.TestCase):
    def test_invalid_relative_names(self):
        for value in ("../a", "a/../b", "C:/a", "/a", "a:b", "AUX.txt", "end.", "a//b", "a\\b"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                safety.relative_parts(value)


@unittest.skipUnless(os.name == "nt", "Windows TxF integration")
class WindowsTxF(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.src = self.base / "원본"
        self.out = self.base / "정리"
        self.log = str(self.base / "job.jsonl")
        self.src.mkdir()
        self.plan = dict(source_root=str(self.src), output_root=str(self.out), items=[], files=[])
        for i, name in enumerate(("a", "b")):
            path = self.src / name
            path.write_text(name)
            mtime = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
            self.plan["files"].append(
                dict(file_id=name, name=name, ext="", selected=True, rel_path=name, size_bytes=1, mtime=mtime)
            )
            self.plan["items"].append(
                dict(
                    plan_id=str(i), file_id=name, action="move", approved=True, target_rel_path="sub/" + name, reason=""
                )
            )

    def execute(self):
        return executor.execute_plan(self.plan, self.log, move_confirmed=True)

    def test_mtime_rounding_and_selected_subset(self):
        file = self.plan["files"][0]
        path = self.src / file["name"]
        stamp = 1_800_000_000_000_000_600
        os.utime(path, ns=(stamp, stamp))
        file["mtime"] = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
        self.plan["items"][1]["approved"] = False
        self.assertEqual(len(self.execute()), 1)
        self.assertTrue((self.src / "b").is_file())
        self.assertEqual(len(executor.rollback_job(self.log)), 1)

    def test_changed_scanned_file_in_same_second_aborts_move(self):
        path = self.src / "a"
        stamp = 1_800_000_000_100_000_000
        os.utime(path, ns=(stamp, stamp))
        files = scanner.scan_files(str(self.src))
        for item, file in zip(self.plan["items"], files):
            item["file_id"] = file["file_id"]
            file["selected"] = True
        self.plan["files"] = files
        path.write_bytes(b"x")
        os.utime(path, ns=(stamp + 100, stamp + 100))
        with self.assertRaisesRegex(ValueError, "변경"):
            self.execute()
        self.assertEqual(path.read_bytes(), b"x")
        self.assertTrue((self.src / "b").exists())
        self.assertFalse(self.out.exists())
        self.assertFalse(Path(self.log).exists())

    def test_missing_target_symlink_probe_is_transient(self):
        try:
            safety.check_symlink_permission(str(self.out))
        except OSError as error:
            # 권한이 없는 토큰도 새 Target 권한 검사까지 도달해야 한다.
            self.assertEqual(error.winerror, 1314)
        self.assertFalse(self.out.exists())

    def test_move_undo_and_resume(self):
        self.assertEqual(len(self.execute()), 2)
        self.assertEqual(len(journal.read_entries(self.log)), 2)
        self.assertEqual(executor.resume_job(self.plan, self.log), [])
        self.assertEqual(len(executor.rollback_job(self.log)), 2)
        self.assertEqual((self.src / "a").read_text(), "a")
        self.assertEqual((self.src / "b").read_text(), "b")
        self.assertFalse(self.out.exists())
        self.assertEqual(executor.rollback_job(self.log), [])
        self.assertEqual(len(journal.read_entries(self.log)), 4)

    def test_conflict_aborts_entire_move_and_record(self):
        target = self.out / "sub"
        target.mkdir(parents=True)
        (target / "b").write_text("external")
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual((target / "b").read_text(), "external")
        self.assertFalse((target / "a").exists())
        self.assertTrue((self.src / "a").exists())
        self.assertFalse(Path(self.log).exists())

    def test_reverse_conflict_aborts_entire_undo(self):
        self.execute()
        (self.src / "a").write_text("external")
        with self.assertRaises((ValueError, OSError)):
            executor.rollback_job(self.log)
        self.assertTrue((self.out / "sub/b").is_file())
        self.assertFalse((self.src / "b").exists())
        self.assertEqual(len(journal.read_entries(self.log)), 2)

    def test_replaced_output_preserved(self):
        self.execute()
        dst = self.out / "sub/a"
        dst.rename(dst.with_suffix(".original"))
        dst.write_text("x")
        with self.assertRaises(ValueError):
            executor.rollback_job(self.log)
        self.assertEqual(dst.read_text(), "x")
        self.assertTrue((self.out / "sub/b").exists())

    def test_no_approval_no_mutation(self):
        with self.assertRaises(ValueError):
            executor.execute_plan(self.plan, self.log)
        for item in self.plan["items"]:
            item["approved"] = False
        self.assertEqual(self.execute(), [])
        self.assertFalse(Path(self.log).exists())

    def need_symlink(self):
        try:
            safety.check_symlink_permission(str(self.base))
        except OSError as exc:
            if exc.winerror == 1314:
                self.skipTest("Windows token lacks symbolic-link privilege")
            raise

    def test_preview_reject_then_approve(self):
        self.need_symlink()
        visited = []

        def confirm(path):
            preview = Path(path)
            visited.append(preview)
            self.assertTrue((preview / "sub/a").is_symlink())
            self.assertEqual((preview / "sub/a").read_text(), "a")
            self.assertTrue((self.src / "a").exists())
            return len(visited) == 2

        self.assertEqual(executor.review_and_execute(self.plan, self.log, confirm), [])
        self.assertFalse(visited[0].exists())
        self.assertFalse(Path(self.log).exists())
        self.assertEqual(len(executor.review_and_execute(self.plan, self.log, confirm)), 2)
        self.assertFalse(visited[1].exists())
        self.assertTrue((self.out / "sub/a").is_file())

    def test_symlink_undo_broken_link(self):
        self.need_symlink()
        for item in self.plan["items"]:
            item["action"] = "symlink"
        self.execute()
        (self.src / "a").unlink()
        self.assertTrue((self.out / "sub/a").is_symlink())
        executor.rollback_job(self.log)
        self.assertFalse(self.out.exists())
        self.assertTrue((self.src / "b").exists())

    def test_failed_second_move_keeps_external_lock_and_source(self):
        from contextlib import closing
        import txf

        with closing(txf.fs.CreateFileW(str(self.src / "b"), txf.fs.GENERIC_READ, 1, None, 3, 0, None)):
            with self.assertRaises(OSError):
                self.execute()
        self.assertTrue((self.src / "a").exists())
        self.assertTrue((self.src / "b").exists())
        self.assertFalse(self.out.exists())
        self.assertFalse(Path(self.log).exists())

    def test_modified_preview_source_never_moved(self):
        self.need_symlink()

        def confirm(path):
            (self.src / "b").write_text("changed")
            return True

        with self.assertRaises(ValueError):
            executor.review_and_execute(self.plan, self.log, confirm)
        self.assertTrue((self.src / "a").exists())
        self.assertFalse(self.out.exists())
        self.assertFalse(Path(self.log).exists())

    def test_preview_preserves_unrelated_files(self):
        self.need_symlink()
        visited = []

        def confirm(path):
            preview = Path(path)
            visited.append(preview)
            (preview / "keep").write_text("external")
            return False

        self.assertEqual(executor.review_and_execute(self.plan, self.log, confirm), [])
        self.assertEqual((visited[0] / "keep").read_text(), "external")
        self.assertFalse((visited[0] / "sub").exists())

    def test_process_exit_before_commit_can_resume(self):
        import json
        import subprocess
        import sys

        args = self.base / "plan.json"
        args.write_text(json.dumps(self.plan), encoding="utf-8")
        script = """
import json, os, sys
from pathlib import Path
import executor
move = executor._move
def interrupt(src, dst, tx):
    move(src, dst, tx)
    os._exit(23)
executor._move = interrupt
executor.execute_plan(json.loads(Path(sys.argv[1]).read_text()), sys.argv[2], move_confirmed=True)
"""
        child = subprocess.run([sys.executable, "-c", script, str(args), self.log], cwd=Path(executor.__file__).parent)
        self.assertEqual(child.returncode, 23)
        self.assertTrue((self.src / "a").exists())
        self.assertFalse(self.out.exists())
        self.assertFalse(Path(self.log).exists())
        self.assertEqual(len(executor.resume_job(self.plan, self.log, move_confirmed=True)), 2)

    def test_cli_approve_and_undo(self):
        import json
        import subprocess
        import sys

        self.need_symlink()
        document = self.base / "plan.json"
        document.write_text(json.dumps(self.plan), encoding="utf-8")
        cmd = [sys.executable, "-X", "utf8", str(Path(executor.__file__).with_name("main.py"))]
        result = subprocess.run(
            [*cmd, "--plan", str(document), "--journal", self.log], input="y\n", encoding="utf-8", capture_output=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.src / "a").exists())
        result = subprocess.run([*cmd, "--undo", self.log], encoding="utf-8", capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.src / "a").exists())

    def test_cli_symlink_approved_subset_and_undo(self):
        import subprocess
        import sys
        import planner

        self.need_symlink()
        for item in self.plan["items"]:
            item["action"] = "symlink"
        document = self.base / "links.json"
        planner.save_plan(self.plan, str(document))
        command = [sys.executable, "-X", "utf8", str(Path(executor.__file__).with_name("main.py")),
                   "--cli", str(self.src), str(self.out)]

        def run_menu(*answers):
            result = subprocess.run(command, input="\n".join(answers) + "\n", encoding="utf-8",
                                    capture_output=True, timeout=30, cwd=self.base)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        output = run_menu("2", str(document), "a 1", "done", self.log, "q")
        self.assertIn("COMMITTED", output)
        link = self.out / "sub" / "a"
        self.assertTrue(link.is_symlink())
        self.assertTrue(link.samefile(self.src / "a"))
        self.assertEqual(link.read_bytes(), b"a")
        self.assertFalse(os.path.lexists(self.out / "sub" / "b"))
        self.assertEqual([p.read_bytes() for p in (self.src / "a", self.src / "b")], [b"a", b"b"])
        entries = journal.read_entries(self.log)
        self.assertEqual([(e["file_id"], e["action"], e["status"]) for e in entries],
                         [("a", "symlink", "COMMITTED")])
        self.assertEqual(Path(entries[0]["src_abs_path"]), self.src / "a")
        self.assertEqual(Path(entries[0]["dst_abs_path"]), link)

        output = run_menu("4", self.log, "y", "q")
        self.assertIn("ROLLED_BACK", output)
        self.assertFalse(os.path.lexists(link))
        self.assertFalse(self.out.exists())
        self.assertEqual([p.read_bytes() for p in (self.src / "a", self.src / "b")], [b"a", b"b"])
        self.assertEqual([(e["file_id"], e["status"]) for e in journal.read_entries(self.log)],
                         [("a", "COMMITTED"), ("a", "ROLLED_BACK")])

    def test_junction_parent_rejected(self):
        import subprocess

        self.out.mkdir()
        external = self.base / "other"
        external.mkdir()
        subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(self.out / "sub"), str(external)],
            check=True,
            capture_output=True,
        )
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(list(external.iterdir()), [])
        self.assertTrue((self.src / "a").exists())
        self.assertFalse(Path(self.log).exists())
