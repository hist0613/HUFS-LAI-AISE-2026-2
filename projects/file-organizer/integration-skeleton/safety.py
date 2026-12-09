"""계획의 경계와 Windows 경로를 검증한다. 실제 작업에서 부모 경로를 다시 잠근다."""

import ntpath
import os
from contextlib import ExitStack
from pathlib import Path, PureWindowsPath
from uuid import uuid4

import txf
from models import Plan


def relative_parts(value: str) -> list[str]:
    if not isinstance(value, str) or "\\" in value:
        raise ValueError(f"잘못된 상대 경로: {value!r}")
    parts = value.split("/")
    for part in parts:
        reserved = ntpath.isreserved(part) if hasattr(ntpath, "isreserved") else PureWindowsPath(part).is_reserved()
        if (
            not part
            or part in (".", "..")
            or part.endswith((" ", "."))
            or reserved
            or any(ord(c) < 32 or c in '<>:"|?*' for c in part)
        ):
            raise ValueError(f"잘못된 상대 경로: {value!r}")
    return parts


def local_path(value: str) -> Path:
    # 경로 검토는 실행 엔진/pywin32가 없어도 가능해야 한다.
    path = Path(value)
    if not path.is_absolute() or (os.name == "nt" and
            (len(path.drive) != 2 or not path.drive[0].isalpha())):
        raise ValueError(f"로컬 드라이브의 절대 경로가 필요합니다: {value!r}")
    for part in path.parts[1:]:
        relative_parts(part)
    return Path(path)


def _validate_dirs(path: Path) -> None:
    for parent in (*reversed(path.parents), path):
        if os.path.lexists(parent) and (parent.is_symlink() or
                getattr(parent.lstat(), "st_file_attributes", 0) & 0x400 or not parent.is_dir()):
            raise ValueError(f"경로가 링크 또는 일반 파일을 지납니다: {parent}")


def validate_roots(source_root: str, output_root: str) -> None:
    source, output = local_path(source_root), local_path(output_root)
    for root in (source, output):
        _validate_dirs(root)
    if not source.is_dir():
        raise FileNotFoundError(source)
    a, b = source.resolve(), output.resolve()
    if a.is_relative_to(b) or b.is_relative_to(a):
        raise ValueError("원본과 결과 폴더가 겹칩니다.")


def check_execution_support(plan: Plan) -> None:
    """읽기 전용 실행 환경 검사. 분류/계획 검토의 선행 조건으로 쓰지 않는다."""
    txf.require_windows()
    validate_plan(plan)
    for root in (plan["source_root"], plan["output_root"]):
        txf.check_volume(local_path(root))


def validate_plan(plan: Plan) -> None:
    try:
        _validate_plan(plan)
    except (KeyError, TypeError) as exc:
        raise ValueError("Plan 필드가 누락되었거나 형식이 잘못되었습니다.") from exc


def _validate_plan(plan: Plan) -> None:
    validate_roots(plan["source_root"], plan["output_root"])
    source, output = Path(plan["source_root"]), Path(plan["output_root"])
    files, paths = set(), set()
    if not isinstance(plan["files"], list) or not isinstance(plan["items"], list):
        raise ValueError("계획의 파일과 항목은 목록이어야 합니다.")
    for file in plan["files"]:
        path = Path(*relative_parts(file["rel_path"]))
        _validate_dirs((source / path).parent)
        fid = file["file_id"]
        if (
            not isinstance(fid, str)
            or not fid
            or fid in files
            or path in paths
            or file["selected"] is not True
            or type(file["size_bytes"]) is not int
            or file["size_bytes"] < 0
            or not isinstance(file["mtime"], str)
            or ("mtime_ns" in file and type(file["mtime_ns"]) is not int)
        ):
            raise ValueError("원본 파일 ID, 선택 여부 또는 경로가 잘못되었습니다.")
        files.add(fid)
        paths.add(path)
    ids, planned, actions = set(), set(), set()
    for item in plan["items"]:
        pid, fid = item["plan_id"], item["file_id"]
        target = output.joinpath(*relative_parts(item["target_rel_path"]))
        _validate_dirs(target.parent)
        if (
            not isinstance(pid, str)
            or not pid
            or pid in ids
            or fid not in files
            or fid in planned
            or type(item["approved"]) is not bool
            or item["action"] not in ("symlink", "move")
        ):
            raise ValueError("잘못된 계획 항목 또는 중복 ID입니다.")
        ids.add(pid)
        planned.add(fid)
        actions.add(item["action"])
    if len(actions) > 1:
        raise ValueError("하나의 계획에는 실행 방식이 하나여야 합니다.")
    if "move" in actions and source.anchor.lower() != output.anchor.lower():
        raise ValueError("실제 이동은 같은 볼륨에서만 가능합니다.")


def check_symlink_permission(output_root: str) -> None:
    root = local_path(output_root)
    with txf.transaction() as tx:
        created = {}
        with ExitStack() as locks:
            txf.pin_dirs(root, tx, locks, create_under=root, created=created)
            probe = str(root / (".japa-check-" + uuid4().hex))
            txf.fs.CreateSymbolicLink(probe, str(root / "probe-target"), Transaction=tx)
            txf.fs.DeleteFileW(probe, Transaction=tx)
        for directory in reversed(created):
            txf.fs.RemoveDirectory(directory, Transaction=tx)
