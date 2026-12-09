"""임시 폴더와 숨겨진 tkinter 창으로 설정 화면을 검증한다."""

import threading
import time
import tkinter as tk
import unittest

import pytest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import folder_config
import gui
from folder_settings import FolderSettings, list_subdirectories


@pytest.mark.usefixtures("gui_root")
class FolderSettingsTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: [widget.destroy() for widget in self.root.winfo_children()])
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.source, self.target = self.directory / "source", self.directory / "target"
        self.source.mkdir()
        self.target.mkdir()
        self.config_path = self.directory / "settings.json"
        config_patch = patch("folder_config.config_path", return_value=self.config_path)
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.saved = Mock()
        self.window = FolderSettings(self.root, [], [], self.saved)
        self.window.withdraw()
        self.addCleanup(lambda: self.window.close() if not self.window.closed else None)

    def pump_until(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertTrue(predicate())

    def test_lazy_tree_selection_and_save(self):
        deep = self.source / "nested" / "deep"
        deep.mkdir(parents=True)
        (self.source / ".hidden").mkdir()
        (self.source / "file.txt").touch()
        with patch("folder_settings.list_subdirectories", wraps=list_subdirectories) as listing:
            self.window.set_root(self.source)
            node = self.window.tree.focus()
            self.pump_until(lambda: node in self.window.loaded)
            listing.assert_called_once_with(self.source.resolve(), self.source.resolve())
            child, = self.window.tree.get_children(node)
            self.assertEqual(self.window.tree.item(child, "text"), "nested")
            self.window.tree.selection_set(child)
            self.window.assign(self.window.source)
            self.window.tree.focus(child)
            self.window.expand()
            self.window.expand()
            self.pump_until(lambda: child in self.window.loaded)
            self.assertEqual(listing.call_count, 2)
        self.window.output.insert("end", str(self.target))
        self.window.save()
        config = folder_config.load_folder_lists()
        self.assertEqual(config["source_roots"], [str((self.source / "nested").resolve())])
        self.saved.assert_called_once_with(config["source_roots"], [str(self.target.resolve())])
        self.assertTrue(self.window.closed)

    def test_invalid_save_and_cancel_do_not_persist(self):
        self.window.source.insert("end", str(self.source))
        self.window.output.insert("end", str(self.source))
        self.window.save()
        self.assertIn("실패", self.window.status.get())
        self.assertFalse(self.config_path.exists())
        self.saved.assert_not_called()
        self.window.output.insert("end", str(self.target))
        self.window.close()
        self.assertFalse(self.config_path.exists())

    def test_reset_confirmation_and_preserve_folders(self):
        folder_config.save_config(str(self.source), str(self.target))
        with patch("folder_settings.messagebox.askyesno", return_value=False):
            self.window.reset()
        self.assertTrue(self.config_path.exists())
        with patch("folder_settings.messagebox.askyesno", return_value=True):
            self.window.reset()
        self.assertFalse(self.config_path.exists())
        self.saved.assert_called_once_with([], [])
        self.assertTrue(self.source.is_dir() and self.target.is_dir())

    def test_listing_failure_can_be_retried(self):
        with patch("folder_settings.list_subdirectories", side_effect=PermissionError("denied")):
            self.window.set_root(self.source)
            self.pump_until(lambda: not self.window.pending)
        self.assertIn("실패", self.window.status.get())
        node = self.window.tree.focus()
        self.window.expand()
        self.pump_until(lambda: node in self.window.loaded)

    def test_slow_old_result_is_ignored_after_root_change(self):
        started, release = threading.Event(), threading.Event()
        def slow(directory, root):
            started.set()
            release.wait(3)
            return []
        with patch("folder_settings.list_subdirectories", side_effect=slow):
            try:
                self.window.set_root(self.source)
                self.assertTrue(started.wait(1))
                old_generation = self.window.generation
                self.window.set_root(self.target)
                new_node = self.window.tree.focus()
                self.window.results.put((old_generation, new_node, [self.source]))
                self.window.after_cancel(self.window.poll_id)
                self.window.poll()
                self.assertNotIn(new_node, self.window.loaded)
                self.window.close()
                self.assertTrue(self.window.stopped.is_set())
            finally:
                release.set()
        self.saved.assert_not_called()

    def test_root_boundary_and_invalid_folder(self):
        with self.assertRaises(ValueError):
            list_subdirectories(self.target, self.source)
        with self.assertRaises(FileNotFoundError):
            self.window.set_root(self.directory / "missing")

    def test_main_window_restores_settings_and_demo_avoids_settings(self):
        folder_config.save_config(str(self.source), str(self.target))
        self.window.close()
        with patch("gui.tk.Tk", return_value=self.root), patch.object(self.root, "mainloop"), patch(
            "folder_config.load_folder_lists", wraps=folder_config.load_folder_lists
        ) as load:
            gui.launch()
            self.root.update()
        load.assert_called_once()
        entries = [widget for row in self.root.children["manual"].winfo_children() for widget in row.winfo_children()
                   if widget.winfo_class() == "TEntry"]
        self.assertEqual([entry.get() for entry in entries[:2]], ["", ""])
        button = next(widget for row in self.root.children["automatic"].winfo_children()
                      for widget in row.winfo_children()
                      if widget.winfo_class() == "TButton" and widget.cget("text") == "default 폴더 설정")
        with patch("gui.FolderSettings") as dialog:
            button.invoke()
            button.invoke()
            dialog.assert_called_once()
            dialog.return_value.lift.assert_called_once()
        for widget in self.root.winfo_children():
            widget.destroy()
        with patch("gui.tk.Tk", return_value=self.root), patch.object(self.root, "mainloop"), patch(
            "folder_config.load_folder_lists", side_effect=AssertionError("demo config I/O")
        ), patch("demo.connect_gui"):
            gui.launch(demo=True)
            self.root.update()

    def test_corrupt_config_is_reported_without_overwriting_it(self):
        self.config_path.write_text("broken", encoding="utf-8")
        self.window.close()
        with patch("gui.tk.Tk", return_value=self.root), patch.object(self.root, "mainloop"), patch(
            "gui.messagebox.showinfo"
        ) as report:
            gui.launch()
            self.root.update()
        report.assert_called_once()
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), "broken")

    def test_multiple_lists_add_remove_and_reopen(self):
        second_source = self.directory / "kakao"
        second_source.mkdir()
        nested_target = self.target / "2026-2"
        nested_target.mkdir()
        for path in (self.source, second_source):
            self.window.set_root(path)
            self.window.assign(self.window.source)
            self.window.assign(self.window.source)
        self.assertEqual(self.window.source.size(), 2)
        for path in (self.target, nested_target):
            self.window.set_root(path)
            self.window.assign(self.window.output)
        self.window.source.selection_set(1)
        self.window.remove(self.window.source)
        self.assertEqual(self.window.source.size(), 1)
        self.window.source.insert("end", str(second_source))
        self.window.save()
        config = folder_config.load_folder_lists()
        self.assertEqual(config["source_roots"], [str(self.source.resolve()), str(second_source.resolve())])
        self.assertEqual(config["output_roots"], [str(self.target.resolve()), str(nested_target.resolve())])
        self.window = FolderSettings(self.root, config["source_roots"], config["output_roots"], self.saved)
        self.window.withdraw()
        self.assertEqual(self.window.source.get(0, "end"), tuple(config["source_roots"]))
        self.assertEqual(self.window.output.get(0, "end"), tuple(config["output_roots"]))
