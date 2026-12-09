"""공통 JSON 규약. TypedDict는 타입 설명이며 실행 중 검증을 대신하지 않는다."""

from typing import Literal, NotRequired, TypedDict

Action = Literal["symlink", "move"]


class WindowsFilePermissions(TypedDict):
    read_only: bool


class ScannedFile(TypedDict):
    file_id: str
    rel_path: str
    name: str
    ext: str
    size_bytes: int
    mtime: str
    selected: bool
    mtime_ns: NotRequired[int]
    permissions: NotRequired[WindowsFilePermissions]


class Excerpt(TypedDict):
    file_id: str
    text: str
    error: str | None


class LLMRequest(TypedDict):
    files: list[ScannedFile]
    output_dirs: list[str]
    excerpts: list[Excerpt]


class PlanItem(TypedDict):
    plan_id: str
    file_id: str
    action: Action
    target_rel_path: str
    reason: str
    approved: bool


class Plan(TypedDict):
    source_root: str
    output_root: str
    files: list[ScannedFile]
    items: list[PlanItem]


class JournalEntry(TypedDict):
    job_id: str
    seq_no: int
    plan_id: str
    file_id: str
    src_abs_path: str
    dst_abs_path: str
    action: Action
    status: Literal["PENDING", "COMMITTED", "ROLLED_BACK", "FAILED", "CONFLICT"]
    timestamp: str
    created_dirs: list[str]
    message: str


class TargetSpec(TypedDict):
    target_id: str
    name: str
    output_dirs: list[str]


class MultiTargetRequest(TypedDict):
    # Source 하나의 파일 묶음. 다른 Source에서 재사용되는 file_id와 섞지 않는다.
    files: list[ScannedFile]
    targets: list[TargetSpec]
    excerpts: list[Excerpt]


class ExecutionResult(TypedDict):
    """Target별 실행 결과. 실패해도 앞서 커밋된 작업의 기록 위치를 유지한다."""
    output_root: str
    journal_path: str
    job_id: str
    status: Literal["NOT_STARTED", "COMMITTED", "FAILED", "ROLLED_BACK"]
    entries: list[JournalEntry]
    message: str
