"""Windows 로컬 NTFS에서 승인 계획, 미리보기, 역방향 작업을 원자적으로 실행한다."""

import os
import re
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import journal
import safety
import txf
from models import JournalEntry, Plan, PlanItem, ScannedFile

MOVE_WARNING = (
    "실제로 파일을 이동한 뒤 프로그램을 거치지 않고 외부에서 위치나 이름을 "
    "변경하면 추적이 불가능해 되돌리기(롤백)가 불가능할 수 있습니다."
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_journal_path(output_root: str) -> str:
    """결과 드라이브에 새 실행 기록 이름을 정한다. 실제 생성은 파일 실행과 함께 한다."""
    output = safety.local_path(output_root)
    directory = next((path for path in (output, *output.parents) if path.is_dir()), None)
    if directory is None:
        raise ValueError(f"실행 기록을 저장할 결과 드라이브에 접근할 수 없습니다: {output}")
    return str(directory / f"japa-{uuid4().hex}.jsonl")


def _items(plan: Plan) -> Iterator[tuple[PlanItem, ScannedFile, Path, Path]]:
    files = {f["file_id"]: f for f in plan["files"]}
    for item in plan["items"]:
        if item["approved"]:
            file = files[item["file_id"]]
            yield (
                item,
                file,
                Path(plan["source_root"]) / file["rel_path"],
                Path(plan["output_root"]) / item["target_rel_path"],
            )


def _journal_path(plan: Plan, value: str) -> Path:
    path = safety.local_path(value)
    output = Path(plan["output_root"])
    resolved = path.resolve()
    if (
        resolved.is_relative_to(Path(plan["source_root"]).resolve())
        or output.is_relative_to(path)
        or path.anchor.lower() != output.anchor.lower()
    ):
        raise ValueError("기록은 결과와 같은 드라이브의 원본 밖 경로여야 합니다.")
    for _, _, _, dst in _items(plan):
        target = dst.resolve()
        if target.is_relative_to(resolved) or resolved.is_relative_to(target):
            raise ValueError(f"목적지와 기록 경로가 겹칩니다: {dst}")
    return path


def _source_stamp(src: Path, handle: Any, scanned: ScannedFile | None = None) -> list[int]:
    if txf.fs.GetFileInformationByHandle(handle)[0] & (0x10 | 0x400):
        raise ValueError(f"일반 파일만 정리할 수 있습니다: {src}")
    state = src.lstat()
    if scanned is not None:
        _check_snapshot(scanned, state)
    return txf.identity(handle) + [state.st_size, state.st_mtime_ns]


def _check_snapshot(file: ScannedFile, state: os.stat_result) -> None:
    expected = datetime.fromisoformat(file["mtime"])
    if expected.tzinfo is None:
        raise ValueError("수정 시간에 시간대가 필요합니다.")
    # 스캐너가 직렬화한 자릿수까지 비교하고, 승인 이후에는 원래의 ns 값 전체를 비교한다.
    fraction = re.search(r"[T ]\d{2}:\d{2}:\d{2}[.,](\d+)", file["mtime"])
    digits = min(len(fraction[1]), 6) if fraction else 0
    unit = 10 ** (6 - digits)
    actual = datetime.fromtimestamp(state.st_mtime, timezone.utc)
    actual = actual.replace(microsecond=actual.microsecond // unit * unit)
    if (file["size_bytes"] != state.st_size or expected != actual
            or ("mtime_ns" in file and file["mtime_ns"] != state.st_mtime_ns)):
        raise ValueError(f"스캔 후 원본이 변경되었습니다: {file['rel_path']}")


def _move(src: Path, dst: Path, tx: Any) -> None:
    txf.fs.MoveFileWithProgress(str(src), str(dst), Flags=0, Transaction=tx)


def _apply(plan: Plan, path: Path, *, preview: bool = False, expected: dict | None = None) -> dict:
    output = Path(plan["output_root"])
    job = dict(
        version=1,
        job_id=uuid4().hex,
        source_root=plan["source_root"],
        output_root=str(path if preview else output),
        entries=[],
        objects={},
        folders={},
        undone=None,
    )
    sources = {}
    with txf.transaction() as tx, ExitStack() as locks:
        txf.pin_dirs(path.parent, tx, locks)
        if preview:
            txf.fs.CreateDirectoryExW(None, str(path), Transaction=tx)
            with closing(txf.open_entry(path, tx)) as root:
                job["folders"][str(path)] = txf.identity(root)
        else:
            record = locks.enter_context(closing(journal.open_job(path, tx, new=True)))
        for index, (item, file, src, final) in enumerate(_items(plan), 1):
            dst = path / item["target_rel_path"] if preview else final
            made = {}
            with ExitStack() as parents:
                txf.pin_dirs(src.parent, tx, parents)
                if preview:
                    # 최종 위치의 가장 가까운 기존 부모에서 파일/하위 폴더 생성 권한을 확인한다.
                    ancestor = next(parent for parent in final.parents if os.path.lexists(parent))
                    txf.pin_dirs(ancestor, tx, parents)
                    access = txf.rights.FILE_ADD_FILE if ancestor == final.parent else txf.rights.FILE_ADD_SUBDIRECTORY
                    with closing(txf.open_handle(ancestor, tx, access, 7)):
                        if os.path.lexists(final):
                            raise ValueError(f"이미 사용 중인 목적지입니다: {final}")
                txf.pin_dirs(dst.parent, tx, parents, create_under=path if preview else output, created=made)
                with closing(txf.open_entry(src, tx, remove=item["action"] == "move")) as handle:
                    stamp = _source_stamp(src, handle, file)
                    pid = item["plan_id"]
                    if expected is not None and expected[pid] != stamp:
                        raise ValueError(f"승인 대기 중 원본이 변경되었습니다: {src}")
                    sources[pid] = stamp
                    if preview or item["action"] == "symlink":
                        txf.fs.CreateSymbolicLink(str(dst), str(src), Transaction=tx)
                        with closing(txf.open_entry(dst, tx)) as link:
                            job["objects"][pid] = txf.identity(link)
                    else:
                        _move(src, dst, tx)
                        job["objects"][pid] = stamp
            job["folders"].update(made)
            job["entries"].append(
                dict(
                    job_id=job["job_id"],
                    seq_no=index,
                    plan_id=pid,
                    file_id=item["file_id"],
                    src_abs_path=str(src),
                    dst_abs_path=str(dst),
                    action="symlink" if preview else item["action"],
                    status="COMMITTED",
                    timestamp=_now(),
                    created_dirs=list(made),
                    message="",
                )
            )
        if not preview:
            journal.store(record, job)
    if preview:
        job["sources"] = sources
    return job


def execute_plan(plan: Plan, journal_path: str, *, move_confirmed: bool = False) -> list[JournalEntry]:
    """승인 항목과 새 작업 기록을 같은 트랜잭션에 커밋한다."""
    safety.validate_plan(plan)
    if not any(item["approved"] for item in plan["items"]):
        return []
    if plan["items"][0]["action"] == "move" and move_confirmed is not True:
        raise ValueError("실제 이동 동의가 필요합니다.")
    validate_execution(plan, journal_path)
    return _commit(plan, _journal_path(plan, journal_path))


def validate_execution(plan: Plan, journal_path: str) -> None:
    """쓰기 없이 실행 조건을 미리 검사한다. 실제 실행에서는 잠금 안에서 다시 검사한다."""
    safety.check_execution_support(plan)
    path = _journal_path(plan, journal_path)
    safety._validate_dirs(path.parent)
    if not path.parent.is_dir():
        raise ValueError("실행 기록의 부모 폴더가 존재해야 합니다.")
    if os.path.lexists(path):
        raise ValueError("실행 기록이 이미 있습니다. 기존 기록을 조회하거나 새 경로를 선택하세요.")
    for _, file, src, dst in _items(plan):
        state = src.lstat()
        if not src.is_file() or src.is_symlink() or getattr(state, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"일반 원본 파일이 아닙니다: {src}")
        _check_snapshot(file, state)
        if os.path.lexists(dst):
            raise ValueError(f"이미 사용 중인 목적지입니다. 다시 검토하세요: {dst}")


def _commit(plan: Plan, path: Path, expected: dict | None = None) -> list[JournalEntry]:
    try:
        return _apply(plan, path, expected=expected)["entries"]
    except FileExistsError as exc:
        raise ValueError("목적지 또는 작업 기록이 이미 있습니다. 계획을 다시 확인해주세요.") from exc


def _inverse_plan(job: dict) -> Plan:
    source, output = Path(job["output_root"]), Path(job["source_root"])
    plan: Plan = {"source_root": str(source), "output_root": str(output), "files": [], "items": []}
    for entry in reversed(job["entries"]):
        src, dst = Path(entry["dst_abs_path"]), Path(entry["src_abs_path"])
        size, mtime_ns = job["objects"][entry["plan_id"]][-2:]
        plan["files"].append(
            dict(
                file_id=entry["file_id"],
                rel_path=src.relative_to(source).as_posix(),
                name=src.name,
                ext=src.suffix.lower(),
                selected=True,
                size_bytes=size,
                mtime=datetime.fromtimestamp(mtime_ns / 1_000_000_000, timezone.utc).isoformat(),
            )
        )
        plan["items"].append(
            dict(
                plan_id=entry["plan_id"],
                file_id=entry["file_id"],
                action="move",
                target_rel_path=dst.relative_to(output).as_posix(),
                approved=True,
                reason="원복",
            )
        )
    return plan


def _undo(job: dict, tx: Any) -> None:
    if job["entries"][0]["action"] == "move":
        for item, _, src, dst in _items(_inverse_plan(job)):
            with ExitStack() as parents:
                txf.pin_dirs(src.parent, tx, parents)
                txf.pin_dirs(dst.parent, tx, parents)
                with closing(txf.open_entry(src, tx, remove=True)) as handle:
                    if _source_stamp(src, handle) != job["objects"][item["plan_id"]]:
                        raise ValueError(f"이동했던 파일이 변경되었습니다: {src}")
                    _move(src, dst, tx)
    else:
        for entry in reversed(job["entries"]):
            src, dst = Path(entry["src_abs_path"]), Path(entry["dst_abs_path"])
            with ExitStack() as parents:
                txf.pin_dirs(dst.parent, tx, parents)
                with closing(txf.open_entry(dst, tx, remove=True)) as handle:
                    if job["objects"][entry["plan_id"]] != txf.identity(handle) or not dst.is_symlink():
                        raise ValueError(f"링크가 교체되었습니다: {dst}")
                    target = Path(os.readlink(dst)).as_posix().removeprefix("//?/")
                    if Path(target) != src:
                        raise ValueError(f"링크가 변경되었습니다: {dst}")
                    txf.fs.DeleteFileW(str(dst), Transaction=tx)
    for name in sorted(job["folders"], key=lambda p: len(Path(p).parts), reverse=True):
        directory = Path(name)
        with ExitStack() as parents:
            txf.pin_dirs(directory.parent, tx, parents)
            with closing(txf.open_entry(directory, tx, remove=True)) as folder:
                attrs = txf.fs.GetFileInformationByHandle(folder)[0]
                if attrs & 0x400 or not attrs & 0x10 or txf.identity(folder) != job["folders"][name]:
                    raise ValueError(f"생성 폴더가 변경되었습니다: {directory}")
                try:
                    txf.fs.RemoveDirectory(name, Transaction=tx)
                except txf.pywintypes.error as exc:
                    if exc.winerror != 145:  # 사용자가 추가한 내용이 있으면 폴더를 보존한다.
                        raise


def review_and_execute(plan: Plan, journal_path: str, confirm: Callable[[str], bool]) -> list[JournalEntry]:
    """제안된 항목을 모두 미리 보여주고 이번 호출의 명시적 동의로만 실행한다."""
    plan = deepcopy(plan)
    safety.validate_plan(plan)
    if not plan["items"]:
        return []
    for item in plan["items"]:
        item["approved"] = True
    validate_execution(plan, journal_path)
    path = _journal_path(plan, journal_path)
    root = Path(plan["output_root"])
    preview_path = root.with_name(root.name + ".japa-" + uuid4().hex)
    if preview_path.is_relative_to(plan["source_root"]):
        raise ValueError("미리보기는 원본 밖에 있어야 합니다.")
    try:
        preview = _apply(plan, preview_path, preview=True)
    except FileExistsError as exc:
        raise ValueError("미리보기 이름 충돌입니다. 계획을 다시 확인해주세요.") from exc
    try:
        approved = confirm(str(preview_path)) is True
    finally:
        with txf.transaction() as tx:
            _undo(preview, tx)
    return _commit(plan, path, preview["sources"]) if approved else []


def resume_job(plan: Plan, journal_path: str, *, move_confirmed: bool = False) -> list[JournalEntry]:
    """기존 커밋은 조회만 한다. 기록 없는 작업은 새로 승인된 계획만 실행한다."""
    safety.validate_plan(plan)
    path = _journal_path(plan, journal_path)
    if not os.path.lexists(path):
        if not any(item["approved"] for item in plan["items"]):
            raise ValueError("실행 기록이 없습니다. 계획을 다시 검토하고 항목을 승인하세요.")
        return execute_plan(plan, journal_path, move_confirmed=move_confirmed)
    history = journal.read_entries(str(path))
    if any(e["status"] == "ROLLED_BACK" for e in history):
        raise ValueError("이미 되돌린 작업입니다. 새 계획을 검토하세요.")
    entries = [e for e in history if e["status"] == "COMMITTED"]
    actual = [
        (e["plan_id"], e["file_id"], e["action"], Path(e["src_abs_path"]), Path(e["dst_abs_path"])) for e in entries
    ]
    compared = deepcopy(plan)
    if not any(item["approved"] for item in compared["items"]):
        # load_plan은 승인을 초기화한다. 기록의 항목만 비교하며 이 분기에서는 실행하지 않는다.
        committed_ids = {entry["plan_id"] for entry in entries}
        for item in compared["items"]:
            item["approved"] = item["plan_id"] in committed_ids
    proposed = [(i["plan_id"], i["file_id"], i["action"], s, d) for i, _, s, d in _items(compared)]
    if actual != proposed:
        raise ValueError("기존 기록과 승인된 계획이 다릅니다.")
    return []


def rollback_job(journal_path: str) -> list[JournalEntry]:
    """기록을 잠그고 커밋된 항목 전체를 역순으로 복구한다. 실패 시 전체 취소."""
    path = safety.local_path(journal_path)
    with txf.transaction() as tx, ExitStack() as locks:
        txf.pin_dirs(path.parent, tx, locks)
        record = locks.enter_context(closing(journal.open_job(path, tx, write=True)))
        job = journal.load(path, record)
        if job["undone"]:
            return []
        _undo(job, tx)
        job["undone"] = _now()
        journal.store(record, job)
    return journal.undo_entries(job)
