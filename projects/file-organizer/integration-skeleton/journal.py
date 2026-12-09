"""한 작업의 실행 결과와 원복 정보를 파일 변경과 같은 TxF에 저장한다."""

import json
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Any

import safety
import txf
from models import JournalEntry


def _validate(job: dict, path: Path) -> None:
    try:
        source, output = (safety.local_path(job[key]) for key in ("source_root", "output_root"))
        if source.is_relative_to(output) or output.is_relative_to(source):
            raise ValueError("기록의 원본과 결과 폴더가 겹칩니다.")
        if (
            job["version"] != 1
            or not job["entries"]
            or path.is_relative_to(source)
            or path.drive.lower() != output.drive.lower()
            or not isinstance(job["job_id"], str)
        ):
            raise ValueError("잘못된 작업 기록입니다.")
        seen_src, seen_dst, seen_ids, seen_files, folders = set(), set(), set(), set(), set()
        for index, entry in enumerate(job["entries"], 1):
            src, dst = (safety.local_path(entry[key]) for key in ("src_abs_path", "dst_abs_path"))
            pid = entry["plan_id"]
            if (
                src == source
                or not src.is_relative_to(source)
                or dst == output
                or not dst.is_relative_to(output)
                or path == dst
                or src in seen_src
                or dst in seen_dst
                or pid in seen_ids
                or entry["file_id"] in seen_files
                or entry["status"] != "COMMITTED"
                or entry["job_id"] != job["job_id"]
                or entry["action"] != job["entries"][0]["action"]
                or entry["action"] not in ("move", "symlink")
                or entry["seq_no"] != index
                or not isinstance(job["objects"][pid], list)
                or len(job["objects"][pid]) != (5 if entry["action"] == "move" else 3)
                or any(type(n) is not int for n in job["objects"][pid])
                or not JournalEntry.__required_keys__.issubset(entry)
            ):
                raise ValueError("잘못된 항목 또는 원복 경로입니다.")
            seen_src.add(src)
            seen_dst.add(dst)
            seen_ids.add(pid)
            seen_files.add(entry["file_id"])
            for name in entry["created_dirs"]:
                folder = safety.local_path(name)
                if not folder.is_relative_to(output) or folder not in dst.parents:
                    raise ValueError("기록의 생성 폴더가 목적지 범위를 벗어납니다.")
                folders.add(name)
        if folders != set(job["folders"]) or not isinstance(job["undone"], (str, type(None))):
            raise ValueError("잘못된 원복 기록입니다.")
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("손상된 작업 기록입니다.") from exc


def load(path: Path, handle: Any) -> dict:
    size = txf.fs.GetFileSize(handle)
    if not size:
        raise ValueError("빈 작업 기록입니다.")
    raw = txf.fs.ReadFile(handle, size)[1]
    job = json.loads(raw.decode("utf-8"))
    _validate(job, path)
    return job


def store(handle: Any, job: dict) -> None:
    data = (json.dumps(job, ensure_ascii=False) + "\n").encode("utf-8")
    txf.fs.SetFilePointer(handle, 0, 0)
    _, written = txf.fs.WriteFile(handle, data)
    if written != len(data):
        raise OSError("작업 기록을 전부 쓰지 못했습니다.")
    txf.fs.SetEndOfFile(handle)


def open_job(path: Path, tx: Any, *, new: bool = False, write: bool = False) -> Any:
    access = txf.win32con.GENERIC_READ
    if new or write:
        access |= txf.win32con.GENERIC_WRITE
    handle = txf.open_handle(path, tx, access, 0, 1 if new else 3)
    info = txf.fs.GetFileInformationByHandle(handle)
    if info[0] & (0x10 | 0x400) or info[7] != 1:
        handle.Close()
        raise ValueError("기록은 독립된 일반 파일이어야 합니다.")
    return handle


def undo_entries(job: dict) -> list[JournalEntry]:
    return [{**e, "status": "ROLLED_BACK", "timestamp": job["undone"]} for e in reversed(job["entries"])]


def read_entries(journal_path: str) -> list[JournalEntry]:
    path = safety.local_path(journal_path)
    with txf.transaction() as tx, ExitStack() as locks:
        txf.pin_dirs(path.parent, tx, locks)
        with closing(open_job(path, tx)) as handle:
            job = load(path, handle)
    return job["entries"] + (undo_entries(job) if job["undone"] else [])
