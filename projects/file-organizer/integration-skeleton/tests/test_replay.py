import json
import sys
import unittest
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from replay import read_replay_entries, replay_steps, visible_files


def entry(seq_no, status, source, destination, *, action="move", message=""):
    return dict(
        job_id="job_01", seq_no=seq_no, plan_id=f"plan_{seq_no}", file_id=f"f_{seq_no}",
        src_abs_path=str(source), dst_abs_path=str(destination), action=action, status=status,
        timestamp="2026-12-08T17:30:00Z", created_dirs=[], message=message,
    )


class ReplayTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.journal = self.root / "job.jsonl"
        # 아래 샘플들은 예전 JSONL 형식의 표시 전용 fallback 테스트다.
        # 실제 TxF 작업 객체는 test_txf와 test_execution_connection에서 검증한다.
        legacy_reader = patch("journal.read_entries", side_effect=NotImplementedError("legacy reader"))
        legacy_reader.start()
        self.addCleanup(legacy_reader.stop)

    def save(self, *entries):
        self.journal.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in entries),
            encoding="utf-8",
        )

    def test_prefers_shared_reader(self):
        row = entry(1, "COMMITTED", self.root / "a", self.root / "b")
        with patch("journal.read_entries", return_value=[row]) as read:
            self.assertEqual(read_replay_entries(str(self.journal)), [row])
        read.assert_called_once_with(str(self.journal))

    def test_reader_reports_bad_line_and_inconsistent_identity(self):
        row = entry(1, "PENDING", self.root / "a", self.root / "b")
        self.save()
        self.assertEqual(read_replay_entries(str(self.journal)), [])
        self.save(row)
        with self.journal.open("a", encoding="utf-8") as stream:
            stream.write("{bad json}\n")
        with self.assertRaisesRegex(ValueError, "2"):
            read_replay_entries(str(self.journal))
        self.save(row, {**row, "dst_abs_path": str(self.root / "other")})
        with self.assertRaisesRegex(ValueError, "2"):
            read_replay_entries(str(self.journal))
        self.save({**row, "created_dirs": [123]})
        with self.assertRaisesRegex(ValueError, "1"):
            read_replay_entries(str(self.journal))

    def test_final_states_use_record_order_and_tree_only_shows_success(self):
        source, output = PureWindowsPath("C:/원본"), PureWindowsPath("C:/정리")
        link_path, move_path = output / "문서/보고서.pdf", output / "텍스트/메모.txt"
        link = entry(3, "COMMITTED", source / "보고서.pdf", link_path, action="symlink")
        move = entry(1, "COMMITTED", source / "메모.txt", move_path)
        failed = entry(2, "FAILED", source / "a", output / "a", message="건너뜀")
        rollback = entry(4, "COMMITTED", source / "b", output / "b")
        self.save(
            {**move, "status": "PENDING"}, {**link, "status": "PENDING"}, link, failed, move,
            rollback, {**rollback, "status": "ROLLED_BACK"},
            entry(5, "PENDING", source / "c", output / "c"),
        )
        steps = replay_steps(read_replay_entries(str(self.journal)))
        self.assertEqual([row["seq_no"] for row in steps], [3, 2, 1, 4, 5])
        self.assertEqual(steps[1]["message"], "건너뜀")
        self.assertEqual(visible_files(steps, 0), {})
        self.assertEqual(visible_files(steps, 1), {link_path: "symlink"})
        self.assertEqual(visible_files(steps, 2), {link_path: "symlink"})
        self.assertEqual(visible_files(steps, 5), {link_path: "symlink", move_path: "move"})

    def test_replay_moves_tracked_path_in_memory_and_preserves_disk(self):
        report, memo = self.root / "보고서.pdf", self.root / "메모.txt"
        report.write_bytes(b"report")
        memo.write_bytes(b"memo")
        output = self.root / "output"
        output.mkdir()
        link, middle, last = output / report.name, output / memo.name, output / "이동.txt"
        self.save(
            entry(1, "COMMITTED", report, link, action="symlink"),
            entry(2, "COMMITTED", memo, middle),
            entry(3, "COMMITTED", middle, last),
        )
        before = self.journal.read_bytes()
        steps = replay_steps(read_replay_entries(str(self.journal)))
        self.assertEqual(set(visible_files(steps, 2)), {link, middle})
        self.assertEqual(set(visible_files(steps, 3)), {link, last})
        self.assertEqual(set(visible_files(steps, 2)), {link, middle})
        self.assertEqual(report.read_bytes(), b"report")
        self.assertEqual(memo.read_bytes(), b"memo")
        self.assertEqual(self.journal.read_bytes(), before)
        self.assertEqual(list(output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
