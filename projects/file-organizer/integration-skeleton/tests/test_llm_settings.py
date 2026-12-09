"""공통 설정 저장과 자동·수동 세 경로의 실제 요청 인자를 검증한다."""

import tkinter as tk
from unittest.mock import Mock, patch

import pytest

import gui
import llm_settings
from manual_batch import ManualBatchWindow, scan_sources
from manual_preview import ManualPreviewWindow
from watch_panel import WatchWindow
from test_gui_modes import control, pump


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    path = tmp_path / "settings" / "llm.json"
    monkeypatch.setattr(llm_settings, "config_path", lambda: path)
    return path


def test_saved_settings_override_environment_and_invalid_save_preserves_file(config_path, monkeypatch):
    monkeypatch.setenv("JAPA_LLM_ENDPOINT", "http://localhost:8000/v1/chat/completions")
    monkeypatch.setenv("JAPA_LLM_MODEL", "environment-model")
    assert llm_settings.load()["model"] == "environment-model"
    with patch("classifier._call_llm") as api:
        saved = llm_settings.save(" http://localhost:9000/v1/chat/completions ", " local-model ")
    api.assert_not_called()
    assert llm_settings.load() == saved and saved["model"] == "local-model"
    original = config_path.read_bytes()
    for endpoint, model in (("file:///bad", "m"), ("http://user:pass@host", "m"), ("http://host:bad", "m"),
                            ("http://host:0", "m"), ("http://host/#fragment", "m"), ("http://local host", "m"),
                            ("http://host", "")):
        with pytest.raises(ValueError):
            llm_settings.save(endpoint, model)
        assert config_path.read_bytes() == original
    with patch("folder_config.os.replace", side_effect=PermissionError("denied")), pytest.raises(PermissionError):
        llm_settings.save("http://host", "new")
    assert config_path.read_bytes() == original
    assert list(config_path.parent.iterdir()) == [config_path]


def test_corrupt_settings_and_cancel_do_not_overwrite(config_path, tk_root):
    config_path.parent.mkdir()
    config_path.write_text("broken", encoding="utf-8")
    with pytest.raises(ValueError):
        llm_settings.load()
    saved = Mock()
    dialog = llm_settings.ConnectionSettings(tk_root, llm_settings.defaults(), saved)
    dialog.fields["model"].set("cancelled")
    dialog.destroy()
    saved.assert_not_called()
    assert config_path.read_text() == "broken"


def test_all_gui_modes_share_settings_and_existing_consent_keeps_its_address(config_path, tk_root, tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "sample.txt").write_text("sample")
    old = llm_settings.save("http://localhost:8000/v1/chat/completions", "old-model")
    root = tk.Toplevel(tk_root)
    gui.reset_state()
    try:
        with patch("gui.tk.Tk", return_value=root), patch.object(root, "mainloop"), patch(
            "folder_config.load_folder_lists", return_value={"source_roots": [str(source)], "output_roots": [str(target)]}
        ):
            gui.launch(source_root=str(source), output_root=str(target))
            root.update()
        control(root, "감지 파일 보기").invoke()
        watch = next(w for w in root.winfo_children() if isinstance(w, WatchWindow))
        notice, = scan_sources([str(source)], [str(target)], {})
        notice.file["selected"] = True
        key = notice.source_root, notice.rel_path
        watch.phase = "running"
        watch.auto_review.set(False)
        watch.ready[key] = notice
        watch.rows[key] = watch.tree.insert("", "end")
        watch.tree.selection_set(watch.rows[key])
        watch.open_review()
        auto = watch.review_window
        pump(root, lambda: not auto.busy)
        assert (auto.endpoint.get(), auto.model.get()) == (old["endpoint"], old["model"])
        control(root, "여러 폴더 정리 (Source / Target)").invoke()
        batch = next(w for w in root.winfo_children() if isinstance(w, ManualBatchWindow))
        control(root, "LLM 연결 설정").invoke()
        settings = next(w for w in root.winfo_children() if isinstance(w, llm_settings.ConnectionSettings))
        settings.fields["endpoint"].set("http://localhost:9000/v1/chat/completions")
        settings.fields["model"].set("new-model")
        with patch("classifier._call_llm") as api:
            settings.save()
        api.assert_not_called()
        new = llm_settings.load()
        # 이미 열린 검토는 표시한 서버로만 전송한다.
        with patch("classifier._call_llm", return_value="[]") as api:
            auto.send()
            pump(root, lambda: not auto.busy)
        assert api.call_args.kwargs == old
        auto.close()
        watch.open_review()
        auto = watch.review_window
        pump(root, lambda: not auto.busy)
        assert (auto.endpoint.get(), auto.model.get()) == (new["endpoint"], new["model"])
        manual = root.children["page"].content.children["manual"]
        control(manual, "파일 탐색").invoke()
        control(manual, "전체 선택").invoke()
        control(manual, "계획 미리보기").invoke()
        single = next(w for w in root.winfo_children() if isinstance(w, ManualPreviewWindow))
        pump(root, lambda: not single.busy)
        batch.scan()
        pump(root, lambda: not batch.busy)
        batch.select_all(True)
        batch.open_review()
        multiple = batch.review_window
        pump(root, lambda: not multiple.busy)
        for window in (single, multiple, auto):
            assert (window.endpoint.get(), window.model.get()) == (new["endpoint"], new["model"])
            assert all(entry.instate(["readonly"]) for entry in window.inputs)
            with patch("classifier._call_llm", return_value="[]") as api:
                window.send()
                pump(root, lambda: not window.winfo_exists() or not window.busy)
            assert api.call_args.kwargs == new
    finally:
        root.destroy()
        gui.reset_state()
