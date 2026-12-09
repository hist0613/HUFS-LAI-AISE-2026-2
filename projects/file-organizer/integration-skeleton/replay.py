"""실행 기록에서 확인 가능한 파일 변화와 Tk 리플레이 화면."""

import json
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from tkinter import ttk

import journal
from models import Action, JournalEntry

_ACTIONS = {"symlink": "심링크 생성", "move": "파일 이동"}
_STATUSES = {
    "PENDING": "완료 기록 없음",
    "COMMITTED": "성공",
    "ROLLED_BACK": "되돌림",
    "FAILED": "실패",
    "CONFLICT": "충돌",
}


def _logged_path(value: str) -> PurePath:
    path = PureWindowsPath(value)
    return path if path.is_absolute() else PurePosixPath(value)


def _parse_entry(raw: bytes) -> JournalEntry:
    row = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(row, dict) or not JournalEntry.__required_keys__ <= row.keys():
        raise ValueError("실행 기록의 필수 필드가 없습니다.")
    text_fields = ("job_id", "plan_id", "file_id", "action", "status", "timestamp", "message")
    if not all(isinstance(row[key], str) for key in text_fields):
        raise ValueError("실행 기록의 문자열 필드가 올바르지 않습니다.")
    if type(row["seq_no"]) is not int or row["seq_no"] < 0:
        raise ValueError("seq_no는 0 이상의 정수여야 합니다.")
    if row["action"] not in _ACTIONS or row["status"] not in _STATUSES:
        raise ValueError("작업 유형 또는 상태가 올바르지 않습니다.")
    if not isinstance(row["created_dirs"], list):
        raise ValueError("created_dirs는 절대 경로 목록이어야 합니다.")
    paths = [row["src_abs_path"], row["dst_abs_path"], *row["created_dirs"]]
    if not all(isinstance(path, str) and _logged_path(path).is_absolute() for path in paths):
        raise ValueError("기록에 절대 경로가 필요합니다.")
    if datetime.fromisoformat(row["timestamp"]).utcoffset() != timedelta(0):
        raise ValueError("timestamp는 UTC ISO 8601 형식이어야 합니다.")
    return row


def read_replay_entries(journal_path: str) -> list[JournalEntry]:
    """공통 기록 읽기를 우선 사용한다. 스텁인 동안에는 리플레이용으로 읽는다."""
    try:
        return journal.read_entries(journal_path)
    except NotImplementedError:
        pass
    path = Path(journal_path)
    if not path.is_absolute():
        raise ValueError("실행 기록에 절대 경로가 필요합니다.")
    entries: list[JournalEntry] = []
    operations: dict[int, tuple[str, ...]] = {}
    identity_fields = ("plan_id", "file_id", "src_abs_path", "dst_abs_path", "action")
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, start=1):
            if not raw.strip():
                continue
            try:
                row = _parse_entry(raw)
                identity = tuple(row[key] for key in identity_fields)
                if entries and row["job_id"] != entries[0]["job_id"]:
                    raise ValueError("한 기록에 여러 작업 ID가 있습니다.")
                if operations.setdefault(row["seq_no"], identity) != identity:
                    raise ValueError("같은 작업의 파일 정보가 바뀌었습니다.")
            except ValueError as error:
                raise ValueError(f"실행 기록 {number}번째 줄: {error}") from error
            entries.append(row)
    return entries


def replay_steps(entries: list[JournalEntry]) -> list[JournalEntry]:
    """같은 작업의 마지막 상태를 선택한 후 그 줄의 기록 순서대로 반환한다."""
    latest: dict[tuple[str, int], JournalEntry] = {}
    for row in reversed(entries):
        latest.setdefault((row["job_id"], row["seq_no"]), row)
    return list(reversed(latest.values()))


def visible_files(steps: list[JournalEntry], position: int) -> dict[PurePath, Action]:
    """현재 단계까지 성공한 작업으로 추가된 파일 경로만 반환한다."""
    files: dict[PurePath, Action] = {}
    for row in steps[:position]:
        if row["status"] != "COMMITTED":
            continue
        if row["action"] == "move":
            files.pop(_logged_path(row["src_abs_path"]), None)
        files[_logged_path(row["dst_abs_path"])] = row["action"]
    return files


def _draw_tree(tree: ttk.Treeview, files: dict[PurePath, Action]) -> None:
    tree.delete(*tree.get_children())
    folders: dict[PurePath, str] = {}
    for path, action in files.items():
        parent = ""
        for folder in reversed(path.parents):
            if folder not in folders:
                folders[folder] = tree.insert(
                    parent, "end", text=folder.name or folder.anchor, open=True
                )
            parent = folders[folder]
        tree.insert(parent, "end", text=path.name, values=(_ACTIONS[action],))


def show_replay(parent: tk.Misc, steps: list[JournalEntry]) -> tk.Toplevel:
    window = tk.Toplevel(parent)
    job = steps[0]["job_id"] if steps else "빈 기록"
    window.title(f"정리 작업 리플레이 · {job}")
    window.geometry("780x520")
    controls = ttk.Frame(window, padding=8)
    controls.pack(fill="x")
    details = tk.Text(window, height=8, wrap="word", padx=8, pady=5)
    details.pack(fill="x", padx=8)
    changes = ttk.Frame(window, padding=8)
    changes.pack(fill="both", expand=True)
    tree = ttk.Treeview(changes, columns=("action",))
    tree.heading("#0", text="기록에서 확인된 경로")
    tree.heading("action", text="작업 유형")
    tree.column("action", width=120, stretch=False)
    scroll = ttk.Scrollbar(changes, orient="vertical", command=tree.yview)
    scroll.pack(side="right", fill="y")
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    position = 0
    timer: str | None = None

    def refresh() -> None:
        text = f"{position} / {len(steps)} 단계" if steps else "이 기록에 재생할 단계가 없습니다."
        if position:
            row = steps[position - 1]
            status = row["status"]
            text += (
                f"\n원본 경로  {row['src_abs_path']}\n대상 경로  {row['dst_abs_path']}"
                f"\n작업 유형  {_ACTIONS[row['action']]}\n결과  {_STATUSES[status]} ({status})"
                f"\n메시지  {row['message']}"
            )
        details.configure(state="normal")
        details.replace("1.0", "end", text)
        details.configure(state="disabled")
        _draw_tree(tree, visible_files(steps, position))
        play.state(["disabled" if timer or position == len(steps) else "!disabled"])
        pause_button.state(["!disabled" if timer else "disabled"])
        previous.state(["!disabled" if position else "disabled"])
        next_step.state(["!disabled" if position < len(steps) else "disabled"])
        reset.state(["!disabled" if position else "disabled"])

    def pause() -> None:
        nonlocal timer
        if timer:
            window.after_cancel(timer)
            timer = None

    def seek(step: int) -> None:
        nonlocal position
        pause()
        position = max(0, min(step, len(steps)))
        refresh()

    def advance() -> None:
        nonlocal position, timer
        position += 1
        timer = window.after(900, advance) if position < len(steps) else None
        refresh()

    play = ttk.Button(controls, text="재생", command=advance)
    pause_button = ttk.Button(controls, text="일시정지", command=lambda: seek(position))
    previous = ttk.Button(controls, text="이전 단계", command=lambda: seek(position - 1))
    next_step = ttk.Button(controls, text="다음 단계", command=lambda: seek(position + 1))
    reset = ttk.Button(controls, text="처음으로", command=lambda: seek(0))
    for button in (play, pause_button, previous, next_step, reset):
        button.pack(side="left", padx=(0, 4))
    window.bind("<Destroy>", lambda event: pause() if event.widget == window else None)
    refresh()
    return window
