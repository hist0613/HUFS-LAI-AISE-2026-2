"""자동·수동 영역 분리와 감시 체크박스의 실제 세션 연결을 검증한다."""

import time
import tkinter as tk
from unittest.mock import patch

import pytest

import folder_config
import gui
from watch_monitor import WatchNotice
from watch_panel import WatchWindow


def children(widget):
    for child in widget.winfo_children():
        yield child
        yield from children(child)


def control(root, text):
    return next(child for child in children(root)
                if child.winfo_class() in ("TButton", "TCheckbutton") and child.cget("text") == text)


def pump(root, condition):
    deadline = time.monotonic() + 4
    while not condition() and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert condition()


@pytest.fixture
def screen(tk_root, tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    config = tmp_path / "settings.json"
    folder_config.save_folder_lists([str(source)], [str(target)], path=config)
    root = tk.Toplevel(tk_root)
    with patch("gui.tk.Tk", return_value=root), patch.object(root, "mainloop"), patch("folder_config.config_path", return_value=config):
        gui.launch()
        root.update()
        root.withdraw()
        try:
            yield root
        finally:
            for watch in [child for child in root.winfo_children() if isinstance(child, WatchWindow)]:
                watch.stop()
                pump(tk_root, lambda: watch.session_thread is None or not watch.session_thread.is_alive())
            root.destroy()


def test_auto_above_separator_manual_and_separate_values(screen):
    content = screen.children["page"].content
    connection, automatic, separator, manual = content.pack_slaves()[:4]
    assert connection is content.children["llm"]
    assert automatic is content.children["automatic"]
    assert separator.winfo_class() == "TSeparator"
    assert manual is content.children["manual"]
    entries = [child for child in children(manual) if child.winfo_class() == "TEntry"]
    assert [entry.get() for entry in entries] == ["", ""]
    entries[0].insert(0, "manual source")
    entries[1].insert(0, "manual target")
    with patch("gui.FolderSettings") as dialog:
        control(automatic, "default 폴더 설정").invoke()
        saved = dialog.call_args.args[3]
        saved(["changed source"], ["changed target"])
    assert [entry.get() for entry in entries] == ["manual source", "manual target"]
    assert str(control(manual, "파일 탐색").cget("state")) == "normal"


def test_main_checkbox_controls_monitor_and_list_has_no_settings(screen):
    automatic = screen.children["page"].content.children["automatic"]
    toggle = control(automatic, "폴더 감시하기")
    toggle.invoke()
    watch = next(child for child in screen.winfo_children() if isinstance(child, WatchWindow))
    pump(screen, lambda: watch.phase == "running")
    assert toggle.instate(["selected"])
    assert watch.auto_review.get()
    assert watch.state() == "withdrawn"
    control(automatic, "감지 파일 보기").invoke()
    assert not any(child.winfo_class() == "TCheckbutton" for child in children(watch))
    toggle.invoke()
    assert not toggle.instate(["selected"])
    assert toggle.instate(["disabled"])
    pump(screen, lambda: watch.phase == "stopped")
    assert not toggle.instate(["disabled"])
    assert not watch.session_thread.is_alive()
    assert watch.status.get() == "감시 종료"


def test_start_failure_unchecks_main_control(screen):
    def failure(sources, targets, recursive, stop, notices):
        notices.put(WatchNotice("error", message="감시 실패: 접근 불가"))
        notices.put(WatchNotice("stopped"))
    with patch("watch_panel.run_session", failure):
        toggle = control(screen.children["page"].content.children["automatic"], "폴더 감시하기")
        toggle.invoke()
        watch = next(child for child in screen.winfo_children() if isinstance(child, WatchWindow))
        pump(screen, lambda: watch.phase == "stopped")
    assert not toggle.instate(["selected"])
    assert "접근 불가" in watch.status.get()


def test_changing_defaults_stops_monitor_and_requires_check_again(screen):
    automatic = screen.children["page"].content.children["automatic"]
    toggle = control(automatic, "폴더 감시하기")
    toggle.invoke()
    watch = next(child for child in screen.winfo_children() if isinstance(child, WatchWindow))
    pump(screen, lambda: watch.phase == "running")
    with patch("gui.FolderSettings") as dialog:
        control(automatic, "default 폴더 설정").invoke()
        dialog.call_args.args[3]([], [])
    assert not toggle.instate(["selected"])
    pump(screen, lambda: watch.phase == "stopped")
    assert "다시 체크" in watch.status.get()
