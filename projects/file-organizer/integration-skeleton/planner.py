"""Role B: 미리보기 이름 확정과 Plan JSON 입출력. 파일 실행은 하지 않는다."""

import json
import re
import stat
from copy import deepcopy
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import cast

from models import Plan, PlanItem, ScannedFile


def _absolute(value: str) -> Path:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("절대 경로 문자열이 필요합니다")
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("현재 운영체제의 정규화된 절대 경로가 필요합니다")
    return path


def _relative(value: str) -> PurePosixPath:
    """정규화하기 전에 원문을 검사해 빈 요소와 상위 경로 등을 차단한다."""
    if (not isinstance(value, str) or any(c in value for c in ("\\", ":", "\x00"))
            or any(part.strip() in ("", ".", "..") for part in value.split("/"))):
        raise ValueError("파일 경로는 /로 구분한 상대 경로여야 합니다")
    return PurePosixPath(value)


def _record(value: object, fields: frozenset[str], label: str, *, optional: frozenset[str] = frozenset()) -> None:
    if not isinstance(value, dict) or not (fields <= value.keys() <= fields | optional):
        raise ValueError(f"{label} 필드가 누락되거나 추가되었습니다")


def _identifier(value: str, seen: set[str], label: str) -> None:
    if not isinstance(value, str) or not value.strip() or value in seen:
        raise ValueError(f"잘못되거나 중복된 {label}입니다")
    seen.add(value)


def _validate_permissions(value: object) -> None:
    if not isinstance(value, dict) or value.keys() != {"read_only"} or type(value["read_only"]) is not bool:
        raise ValueError("permissions는 read_only 불리언을 가진 객체여야 합니다")


def _validate_file(file: ScannedFile) -> None:
    if "permissions" in file:
        _validate_permissions(file["permissions"])
    if "mtime_ns" in file and type(file["mtime_ns"]) is not int:
        raise ValueError("mtime_ns는 정수여야 합니다")
    relative = _relative(file["rel_path"])
    if file["name"] != relative.name:
        raise ValueError("name이 rel_path의 파일명과 다릅니다")
    ext = file["ext"]
    if not isinstance(ext, str) or ext != ext.lower():
        raise ValueError("ext는 소문자 문자열이어야 합니다")
    if ext:
        if not ext.startswith(".") or len(ext) == 1 or not relative.name.lower().endswith(ext):
            raise ValueError("확장자와 파일명이 일치하지 않습니다")
    elif relative.suffix:
        raise ValueError("확장자와 파일명이 일치하지 않습니다")
    if type(file["size_bytes"]) is not int or file["size_bytes"] < 0:
        raise ValueError("size_bytes는 0 이상의 정수여야 합니다")
    if file["selected"] is not True:
        raise ValueError("계획에는 선택된 파일만 저장할 수 있습니다")
    stamp = file["mtime"]
    if not isinstance(stamp, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|\+00:00)", stamp
    ):
        raise ValueError("mtime은 UTC ISO 8601 시각이어야 합니다")
    datetime.fromisoformat(stamp)  # 윤년, 일자 및 시각 범위 검사


def _validate_plan(data: object) -> Plan:
    """저장 형식과 매핑만 검사한다. 실제 루트 경계·권한은 safety의 책임이다."""
    _record(data, Plan.__required_keys__, "Plan")
    plan = cast(Plan, data)
    _absolute(plan["source_root"])
    _absolute(plan["output_root"])
    if not isinstance(plan["files"], list) or not isinstance(plan["items"], list):
        raise ValueError("files와 items는 배열이어야 합니다")

    file_ids: set[str] = set()
    for file in plan["files"]:
        _record(file, ScannedFile.__required_keys__, "ScannedFile", optional=ScannedFile.__optional_keys__)
        _identifier(file["file_id"], file_ids, "file_id")
        _validate_file(file)

    plan_ids: set[str] = set()
    action = None
    for item in plan["items"]:
        _record(item, PlanItem.__required_keys__, "PlanItem")
        _identifier(item["plan_id"], plan_ids, "plan_id")
        file_id = item["file_id"]
        if not isinstance(file_id, str) or file_id not in file_ids:
            raise ValueError("알 수 없거나 이미 계획에 사용한 file_id입니다")
        file_ids.remove(file_id)
        if item["action"] not in ("symlink", "move"):
            raise ValueError("지원하지 않는 action입니다")
        if action is not None and action != item["action"]:
            raise ValueError("하나의 계획에 서로 다른 action을 사용할 수 없습니다")
        action = item["action"]
        _relative(item["target_rel_path"])
        if not isinstance(item["reason"], str) or type(item["approved"]) is not bool:
            raise ValueError("reason은 문자열, approved는 불리언이어야 합니다")
    return plan


def _directory_entries(directory: Path) -> dict[str, str]:
    """끊어진 링크도 이름을 차지한다. 없는 폴더는 만들지 않고 빈 목록으로 본다."""
    try:
        mode = directory.lstat().st_mode
    except FileNotFoundError:
        return {}
    except NotADirectoryError as error:
        raise ValueError(f"상위 경로에 파일이 있습니다: {directory}") from error
    if stat.S_ISLNK(mode):
        try:
            mode = directory.stat().st_mode
        except FileNotFoundError as error:
            raise ValueError(f"상위 경로가 끊어진 링크입니다: {directory}") from error
    if not stat.S_ISDIR(mode):
        raise ValueError(f"상위 경로가 디렉터리가 아닙니다: {directory}")

    entries: dict[str, str] = {}
    for entry in directory.iterdir():
        key = entry.name.casefold()
        # Linux에 Foo와 foo가 공존하면 부모로 쓸 때만 모호성을 오류로 처리한다.
        entries[key] = "" if key in entries else entry.name
    return entries


def _number_parts(name: str) -> tuple[str, str, int]:
    """복합 확장자는 함께 보존하고 끝의 ' (숫자)'는 다음 번호부터 시작한다."""
    # 이름 앞부분에 점이 있어도 기존 번호를 먼저 찾는다.
    match = re.search(r" \(([0-9]+)\)((?:\.[^.\s]+)*)\Z", name)
    if match:
        return name[:match.start()], match[2], int(match[1]) + 1
    suffix = "".join(PurePosixPath(name).suffixes)
    return name.removesuffix(suffix), suffix, 1


def _existing_names(root: Path, parent: PurePosixPath,
                    listings: dict[Path, dict[str, str]]) -> dict[str, str]:
    """각 폴더를 한 번만 읽고 실제 디스크의 대소문자를 따라 하위 폴더를 찾는다."""
    directory = root
    if directory not in listings:
        listings[directory] = _directory_entries(directory)
    for part in parent.parts:
        actual = listings[directory].get(part.casefold(), part)
        if not actual:
            raise ValueError(f"대소문자만 다른 상위 경로가 여럿입니다: {directory / part}")
        directory /= actual
        if directory not in listings:
            listings[directory] = _directory_entries(directory)
    return listings[directory]


def resolve_conflicts(plan: Plan) -> Plan:
    """검토 전용. 입력 순서대로 이름을 확정하며 디스크에는 쓰지 않는다."""
    _validate_plan(plan)
    root = Path(plan["output_root"])
    result = deepcopy(plan)
    targets = [PurePosixPath(item["target_rel_path"]) for item in result["items"]]

    # 필요한 폴더와 원래 요청된 이름을 먼저 예약한다. 숫자를 붙일 때도 이를 피한다.
    requested = {str(target).casefold() for target in targets}
    folders = {str(parent).casefold() for target in targets for parent in target.parents}
    conflict = requested & folders
    if conflict:
        raise ValueError(f"같은 경로를 파일과 디렉터리로 지정했습니다: {min(conflict)}")

    listings: dict[Path, dict[str, str]] = {}
    used: set[str] = set()
    next_numbers: dict[tuple[str, str, str], int] = {}
    for item, target in zip(result["items"], targets):
        existing = _existing_names(root, target.parent, listings)
        candidate = target
        if target.name.casefold() in existing or str(target).casefold() in used:
            stem, suffix, start = _number_parts(target.name)
            group = (str(target.parent).casefold(), stem.casefold(), suffix.casefold())
            number = max(start, next_numbers.get(group, 1))
            while True:
                candidate = target.with_name(f"{stem} ({number}){suffix}")
                key = str(candidate).casefold()
                if (candidate.name.casefold() not in existing and key not in used
                        and key not in folders and key not in requested):
                    break
                number += 1
            if start == 1:
                next_numbers[group] = number + 1
        used.add(str(candidate).casefold())
        item["target_rel_path"] = str(candidate)
        item["approved"] = False
    return result


def _outside_source(plan: Plan, path: Path) -> None:
    """계획 파일 자체의 위치만 보호한다. 링크를 거치는 부모 경로도 확인한다."""
    source = _absolute(plan["source_root"])
    if path.is_relative_to(source) or path.resolve().is_relative_to(source.resolve()):
        raise ValueError("계획 파일은 원본 폴더 밖에 두어야 합니다")


def save_plan(plan: Plan, path: str) -> None:
    """계획을 UTF-8로 새로 저장한다. 기존 파일·링크를 덮어쓰지 않는다."""
    destination = _absolute(path)
    _validate_plan(plan)
    _outside_source(plan, destination)
    payload = (json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    with destination.open("xb") as stream:
        stream.write(payload)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record: dict[str, object] = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"계획 JSON에 중복된 키가 있습니다: {key}")
        record[key] = value
    return record


def load_plan(path: str) -> Plan:
    """저장 구조를 검사하고 승인을 해제한다. 호출자는 workflow.prepare_review로 재검토한다."""
    source = _absolute(path)
    try:
        with source.open(encoding="utf-8") as stream:
            data = json.load(stream, object_pairs_hook=_unique_keys)
    except RecursionError as error:
        raise ValueError("계획 JSON의 중첩이 너무 깊습니다") from error
    plan = _validate_plan(data)
    _outside_source(plan, source)
    for item in plan["items"]:
        item["approved"] = False
    return plan
