import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import pytest

import gui
import llm_settings
import planner
import safety
from manual_preview import ManualPreviewWindow
from test_background import pump
from test_gui_modes import control
from test_gui_manual_review import descendants, manual_review


def open_preview(root, buttons):
    buttons["파일 탐색"].invoke()
    buttons["전체 선택"].invoke()
    buttons["계획 미리보기"].invoke()
    window = next(w for w in root.winfo_children() if isinstance(w, ManualPreviewWindow))
    pump(root, lambda: not window.busy)
    return window


def test_manual_preview_sends_displayed_payload_to_chosen_host_and_model(manual_review, monkeypatch, tmp_path):
    root, buttons, _, _, plan = manual_review
    (Path(plan["output_root"]) / "meeting-notes").mkdir()
    monkeypatch.delenv("JAPA_LLM_API_KEY", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    received = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, body))
            release.wait(15)
            first = json.loads(body["messages"][1]["content"])["files"][0]
            proposal = [dict(file_id=first["file_id"], target_rel_path=first["name"], reason="test")]
            response = json.dumps({"choices": [{"finish_reason": "stop", "message": {
                "content": json.dumps(proposal)}}]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            endpoint = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
            monkeypatch.setattr(llm_settings, "config_path", lambda: tmp_path / "llm.json")
            control(root, "LLM 연결 설정").invoke()
            settings = next(w for w in root.winfo_children() if isinstance(w, llm_settings.ConnectionSettings))
            settings.fields["endpoint"].set(endpoint)
            settings.fields["model"].set("manual-model")
            settings.save()
            window = open_preview(root, buttons)
            shown = json.loads(window.payload.get("1.0", "end"))
            assert shown["output_dirs"] == ["meeting-notes"]
            assert len(shown["files"]) == 3 and shown["excerpts"] == []
            assert not received
            assert window.endpoint.get() == endpoint and window.model.get() == "manual-model"
            window.send_button.invoke()
            window.send_button.invoke()
            tick = []
            root.after(1, lambda: tick.append(True))
            pump(root, lambda: received and tick)
            assert window.busy and len(received) == 1
            path, body = received[0]
            assert path == "/v1/chat/completions" and body["model"] == "manual-model"
            assert json.loads(body["messages"][1]["content"]) == shown
            release.set()
            pump(root, lambda: not window.winfo_exists() or not window.busy)
            assert not window.winfo_exists(), window.status.get()
            assert "보류 2개" in gui.get_state()["last_notice"]
            assert not gui.get_state()["plan"]["items"][0]["approved"]

            reopened = open_preview(root, buttons)
            assert reopened.endpoint.get() == endpoint and reopened.model.get() == "manual-model"
            reopened.destroy()
            assert len(received) == 1
        finally:
            release.set()
            server.shutdown()
            thread.join(5)


def test_editing_paths_invalidates_approved_plan_and_delayed_response(manual_review, tmp_path):
    root, buttons, after, _, _ = manual_review
    manual = root.children["page"].content.children["manual"]
    source, target = [w for w in descendants(manual) if isinstance(w, ttk.Entry)]
    after.selection_set("item:1")
    buttons["선택 항목 승인"].invoke()
    assert buttons["승인 항목 실행"].instate(["!disabled"])
    target.delete(0, "end")
    target.insert(0, str(tmp_path / "different-output"))
    assert gui.get_state()["plan"] is None and gui.get_state()["files"]
    assert buttons["승인 항목 실행"].instate(["disabled"])
    window = open_preview(root, buttons)
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def delayed(*args, **kwargs):
        started.set()
        release.wait(5)
        finished.set()
        return "[]"

    with patch("classifier._call_llm", side_effect=delayed):
        try:
            window.send_button.invoke()
            pump(root, started.is_set)
            source.delete(0, "end")
            source.insert(0, str(tmp_path))
            assert not window.winfo_exists()
            assert not gui.get_state()["files"] and gui.get_state()["plan"] is None
        finally:
            release.set()
        pump(root, finished.is_set)
        root.update()
        assert gui.get_state()["plan"] is None


def test_reopened_plan_uses_selected_journal_and_removes_only_moved_rows(manual_review, tmp_path):
    root, buttons, after, history, plan = manual_review
    try:
        safety.check_execution_support(plan)
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(str(error))
    plan_path, log_path = tmp_path / "plan.json", tmp_path / "chosen.jsonl"
    planner.save_plan(plan, str(plan_path))
    manual = root.children["page"].content.children["manual"]
    source, target = [w for w in descendants(manual) if isinstance(w, ttk.Entry)]
    source.delete(0, "end")
    target.delete(0, "end")
    with patch("gui.filedialog.askopenfilename", return_value=str(plan_path)), patch(
        "gui.filedialog.asksaveasfilename", return_value=str(log_path)
    ), patch("gui.messagebox.askyesno", return_value=True):
        buttons["저장 계획 재검토 / 완료 확인"].invoke()
        assert source.get() == plan["source_root"] and target.get() == plan["output_root"]
        after.selection_set("item:2")
        buttons["선택 항목 승인"].invoke()
        buttons["승인 항목 실행"].invoke()
        assert log_path.is_file()
        assert {file["name"] for file in gui.get_state()["files"]} == {"first.txt", "third.txt"}
        buttons["저장 계획 재검토 / 완료 확인"].invoke()
        assert gui.get_state()["plan"] is None and "완료된 작업" in gui.get_state()["last_notice"]
        history.selection_set("job:0")
        buttons["선택 이력 되돌리기"].invoke()
        assert (Path(source.get()) / "second.txt").read_text() == "second.txt"
        selected = {file["name"]: file["selected"] for file in gui.get_state()["files"]}
        assert selected == {"first.txt": True, "second.txt": False, "third.txt": True}
