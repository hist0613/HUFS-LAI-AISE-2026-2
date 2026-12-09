import sys
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    # 파일을 직접 실행할 때 통합 스켈레톤의 모듈을 찾을 수 있게 한다.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cli import select_files
from test_contracts import sample_file


class SelectFilesTests(unittest.TestCase):
    def test_toggles_checkboxes_and_preserves_input_and_order(self):
        files = [sample_file("first", True), sample_file("second", False)]
        before = deepcopy(files)
        output = StringIO()
        with patch("builtins.input", side_effect=["3", "2", "1", "done"]), redirect_stdout(output):
            result = select_files(files)
        self.assertEqual(result, [{**before[0], "selected": False}, {**before[1], "selected": True}])
        self.assertEqual(files, before)
        self.assertIsNot(result[0], files[0])
        self.assertIn("[x]", output.getvalue())
        self.assertIn("[ ]", output.getvalue())

    def test_cancel_and_interrupted_input_clear_every_selection(self):
        files = [sample_file()]
        for cancel in ("q", EOFError(), KeyboardInterrupt()):
            with self.subTest(cancel=cancel):
                with patch("builtins.input", side_effect=[cancel]), redirect_stdout(StringIO()):
                    result = select_files(files)
                self.assertEqual(result, [{**files[0], "selected": False}])

    def test_empty_list_returns_without_input(self):
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            self.assertEqual(select_files([]), [])

    def test_select_all_and_blank_input_requires_done(self):
        files = [sample_file("first", False), sample_file("second", False)]
        output = StringIO()
        with patch("builtins.input", side_effect=["", "a", "done"]), redirect_stdout(output):
            result = select_files(files)
        self.assertEqual([file["selected"] for file in result], [True, True])
        self.assertIn("done", output.getvalue())
        self.assertIn("전체 파일", output.getvalue())

        files_all = [sample_file("first", True), sample_file("second", False)]
        with patch("builtins.input", side_effect=["all", "done"]), redirect_stdout(StringIO()):
            result_all = select_files(files_all)
        self.assertEqual([file["selected"] for file in result_all], [True, True])


if __name__ == "__main__":
    unittest.main()
