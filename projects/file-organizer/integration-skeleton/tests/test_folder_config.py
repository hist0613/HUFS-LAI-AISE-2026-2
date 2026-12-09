"""사용자 설정 대신 임시 폴더에만 설정을 저장한다."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import folder_config as config


class FolderConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source, self.output = self.root / "source", self.root / "target"
        self.source.mkdir()
        self.output.mkdir()
        self.path = self.root / "settings" / "folders.json"

    def save(self):
        return config.save_config(str(self.source), str(self.output), path=self.path)

    def test_save_load_change_and_reset_preserve_user_files(self):
        marker = self.source / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        self.assertIsNone(config.load_config(self.path))
        expected = self.save()
        self.assertEqual(config.load_config(self.path), expected)
        changed = self.root / "new-target"
        changed.mkdir()
        config.save_config(str(self.source), str(changed), path=self.path)
        self.assertEqual(config.load_config(self.path)["output_root"], str(changed.resolve()))
        config.reset_config(self.path)
        config.reset_config(self.path)
        self.assertIsNone(config.load_config(self.path))
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
        self.assertTrue(self.output.is_dir())

    def test_invalid_roots_do_not_replace_saved_settings(self):
        self.save()
        original = self.path.read_bytes()
        nested = self.source / "nested"
        nested.mkdir()
        file = self.root / "file"
        file.touch()
        for source, output in ((self.source, self.source), (self.source, nested),
                               (nested, self.source), (self.source, self.source / ".." / "source"),
                               (self.source, self.root / "missing"),
                               (file, self.output), ("relative", self.output), (None, self.output)):
            with self.subTest(source=source, output=output):
                with self.assertRaises((ValueError, OSError)):
                    config.save_config(str(source) if source is not None else None, str(output), path=self.path)
                self.assertEqual(self.path.read_bytes(), original)

    def test_corrupt_schema_and_removed_target_are_reported(self):
        self.path.parent.mkdir()
        for raw in ("{", "null", "[]", "{}", json.dumps({"source_root": 1, "output_root": []})):
            self.path.write_text(raw, encoding="utf-8")
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                config.load_config(self.path)
        self.path.write_bytes(b"\xff")
        with self.assertRaises(ValueError):
            config.load_config(self.path)
        self.save()
        self.output.rmdir()
        with self.assertRaises(FileNotFoundError):
            config.load_config(self.path)

    def test_failed_replace_preserves_old_settings_and_cleans_temporary(self):
        self.save()
        original = self.path.read_bytes()
        with patch("folder_config.os.replace", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                self.save()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        with patch("folder_config.Path.read_text", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                config.load_config(self.path)

    def test_default_config_location_uses_user_settings_directory(self):
        variable = "LOCALAPPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"
        with patch.dict(os.environ, {variable: str(self.root)}):
            self.assertEqual(config.config_path(), self.root / "JAPA" / "folders.json")

    def test_alias_resolving_to_source_is_rejected(self):
        # 심링크/정션의 플랫폼별 생성 권한 없이 resolve 결과에 대한 중첩 검증.
        with patch("folder_config.Path.resolve", return_value=self.source):
            with self.assertRaises(ValueError):
                config.validate_folders(str(self.source), str(self.output))

    def test_multiple_lists_and_legacy_migration(self):
        self.save()
        original = self.path.read_bytes()
        self.assertEqual(config.load_folder_lists(self.path), {
            "source_roots": [str(self.source.resolve())], "output_roots": [str(self.output.resolve())]})
        self.assertEqual(self.path.read_bytes(), original)
        second = self.root / "kakao"
        second.mkdir()
        nested = self.output / "2026-2"
        nested.mkdir()
        expected = config.save_folder_lists([str(self.source), str(second)],
                                            [str(self.output), str(nested)], path=self.path)
        self.assertEqual(config.load_folder_lists(self.path), expected)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), expected)
        config.reset_config(self.path)
        self.assertIsNone(config.load_folder_lists(self.path))

    def test_invalid_lists_preserve_settings(self):
        self.save()
        original = self.path.read_bytes()
        nested = self.source / "child"
        nested.mkdir()
        cases = [([], [str(self.output)]), ([str(self.source)], []),
                 (str(self.source), [str(self.output)]), ([1], [str(self.output)]),
                 ([str(self.source), str(nested)], [str(self.output)]),
                 ([str(self.source)], [str(self.output), str(self.output)]),
                 ([str(self.source)], [str(self.output), str(nested)])]
        for sources, targets in cases:
            with self.subTest(sources=sources, targets=targets), self.assertRaises(ValueError):
                config.save_folder_lists(sources, targets, path=self.path)
            self.assertEqual(self.path.read_bytes(), original)

    def test_invalid_multi_schema_is_reported(self):
        self.path.parent.mkdir()
        for value in ({"source_roots": [], "output_roots": []}, {"source_roots": []},
                      {"source_roots": "bad", "output_roots": []}, [], None):
            self.path.write_text(json.dumps(value), encoding="utf-8")
            with self.subTest(value=value), self.assertRaises(ValueError):
                config.load_folder_lists(self.path)
