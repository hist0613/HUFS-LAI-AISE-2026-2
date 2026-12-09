"""프로세스 잠금, 숨긴 Tk 감시, 재표시 및 종료를 임시 폴더에서 검증한다."""

import subprocess
import sys
import time
import tkinter as tk
from unittest.mock import Mock, patch

import pytest

from app_session import AppSession
from background_ui import BackgroundUI
from watch_panel import WatchWindow


def pump(root, condition, seconds=8):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert condition()


def test_process_lock_commands_and_recovery(tmp_path):
    owner = AppSession(tmp_path)
    assert owner.acquire()
    script = "from app_session import AppSession; from pathlib import Path; import sys; s=AppSession(Path(sys.argv[1])); print(s.acquire()); s.send('show'); s.close()"
    try:
        child = subprocess.run([sys.executable, "-c", script, str(tmp_path)], capture_output=True, text=True, timeout=5)
        assert child.returncode == 0, child.stderr
        assert child.stdout.strip() == "False"
        assert owner.commands() == ["show"]
        assert owner.commands() == []
        with pytest.raises(ValueError):
            owner.send("execute")
    finally:
        owner.close()
    # 잠금 파일이 남아도 잠금 해제 후 재실행할 수 있다.
    again = AppSession(tmp_path)
    assert again.acquire()
    again.close()


def test_abnormal_process_exit_releases_lock(tmp_path):
    script = "from app_session import AppSession; from pathlib import Path; import sys,os; s=AppSession(Path(sys.argv[1])); assert s.acquire(); s.send('quit'); os._exit(0)"
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path)], timeout=5)
    assert result.returncode == 0
    session = AppSession(tmp_path)
    try:
        assert session.acquire()
        assert session.commands() == []
    finally:
        session.close()


def test_hidden_native_monitor_shows_consent_and_shuts_down(tk_root, tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "nested").mkdir()
    root = tk.Toplevel(tk_root)
    watch = WatchWindow(root, lambda: ([str(source)], [str(target)]))
    ui = BackgroundUI(root, None, lambda: watch)
    watch.auto_review.set(True)
    try:
        watch.start()
        pump(tk_root, lambda: watch.phase == "running")
        ui.close_window()
        assert root.state() == "withdrawn"
        assert not watch.stop_requested.is_set()
        path = source / "nested" / "report.txt"
        path.write_text("temporary test", encoding="utf-8")
        pump(tk_root, lambda: watch.review_window is not None and watch.review_window.stage == "consent")
        assert watch.review_window.state() == "normal"
        assert "nested/report.txt" in watch.review_window.payload.get("1.0", "end")
        assert root.state() == "withdrawn"
        assert path.read_text(encoding="utf-8") == "temporary test"
        assert not list(target.iterdir())
        watch.review_window.close()
        ui.show()
        assert root.state() == watch.state() == "normal"
        ui.quit()
        pump(tk_root, lambda: not root.winfo_exists())
        assert not watch.session_thread.is_alive()
    finally:
        if root.winfo_exists():
            watch.stop()
            pump(tk_root, lambda: watch.session_thread is None or not watch.session_thread.is_alive())
            root.destroy()


def test_commands_reuse_window_and_wait_for_busy_review(tk_root, tmp_path):
    session = AppSession(tmp_path)
    assert session.acquire()
    root = tk.Toplevel(tk_root)
    watch = WatchWindow(root, lambda: ([], []))
    ui = BackgroundUI(root, session, lambda: watch)
    try:
        root.withdraw()
        session.send("show")
        pump(tk_root, lambda: root.state() == "normal")
        review = Mock()
        review.busy = True
        watch.review_window = review
        session.send("quit")
        pump(tk_root, lambda: ui.quitting)
        assert root.winfo_exists()
        review.invalidate.assert_not_called()
        review.busy = False
        pump(tk_root, lambda: not root.winfo_exists())
        review.invalidate.assert_called()
    finally:
        if root.winfo_exists():
            root.destroy()
        session.close()


def test_hidden_monitor_error_restores_status_window(tk_root):
    root = tk.Toplevel(tk_root)
    watch = WatchWindow(root, lambda: ([], []))
    ui = BackgroundUI(root, None, lambda: watch)
    try:
        watch.status.set("감시 오류: 테스트 오류")
        root.withdraw()
        watch.withdraw()
        pump(tk_root, lambda: root.state() == "normal")
        assert watch.state() == "normal"
        assert "테스트 오류" in watch.status.get()
    finally:
        root.destroy()


def test_main_reuses_existing_session_without_launching_gui(tmp_path):
    import main
    session = AppSession(tmp_path)
    assert session.acquire()
    try:
        for option, expected in [("--gui", ["show"]), ("--background", ["background"]), ("--stop-background", ["quit"])]:
            with patch("sys.argv", ["main.py", option]), patch("app_session.AppSession", side_effect=lambda: AppSession(tmp_path)), patch("gui.launch") as launch:
                assert main.main() == 0
                launch.assert_not_called()
            assert session.commands() == expected
    finally:
        session.close()


def test_background_launch_loads_config_and_enables_review(tk_root, tmp_path):
    import gui
    import folder_config
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    config = tmp_path / "folders.json"
    folder_config.save_folder_lists([str(source)], [str(target)], path=config)
    root = tk.Toplevel(tk_root)
    def start(watch):
        watch.phase = "running"
    def run():
        root.update()
        watch, = [child for child in root.winfo_children() if isinstance(child, WatchWindow)]
        assert watch.auto_review.get()
        assert watch.configuration() == ([str(source.resolve())], [str(target.resolve())])
        assert root.state() == watch.state() == "withdrawn"
    try:
        with patch("gui.tk.Tk", return_value=root), patch.object(root, "mainloop", side_effect=run), patch("folder_config.config_path", return_value=config), patch.object(WatchWindow, "start", start):
            gui.launch(background=True)
    finally:
        root.destroy()


def test_background_command_starts_watch_in_existing_idle_gui(tk_root, tmp_path):
    import folder_config
    import gui
    source, target = tmp_path / "input", tmp_path / "output"
    source.mkdir()
    target.mkdir()
    config = tmp_path / "folders.json"
    folder_config.save_folder_lists([str(source)], [str(target)], path=config)
    session = AppSession(tmp_path / "session")
    assert session.acquire()
    root = tk.Toplevel(tk_root)

    def run():
        session.send("background")
        pump(root, lambda: any(isinstance(w, WatchWindow) and w.phase == "running"
                               for w in root.winfo_children()))
        watch, = (w for w in root.winfo_children() if isinstance(w, WatchWindow))
        assert watch.configuration() == ([str(source)], [str(target)])
        watch.stop()
        pump(root, lambda: watch.phase == "stopped")

    try:
        with patch("gui.tk.Tk", return_value=root), patch.object(root, "mainloop", side_effect=run), patch(
            "folder_config.config_path", return_value=config
        ):
            gui.launch(session=session)
    finally:
        root.destroy()
        session.close()


def test_missing_background_settings_opens_window(tk_root, tmp_path):
    import gui
    root = tk.Toplevel(tk_root)
    try:
        with patch("gui.tk.Tk", return_value=root), patch.object(root, "mainloop", side_effect=root.update), patch("folder_config.config_path", return_value=tmp_path / "missing.json"), patch("gui.messagebox.showerror") as error:
            gui.launch(background=True)
            error.assert_called_once()
            assert root.state() == "normal"
            assert not any(isinstance(child, WatchWindow) for child in root.winfo_children())
    finally:
        root.destroy()
