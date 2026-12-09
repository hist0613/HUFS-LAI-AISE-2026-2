"""감지 파일의 요청별 동의·검토 상태. 실제 변경은 기존 executor에만 위임한다."""

import copy
import threading
import uuid
from pathlib import Path, PurePosixPath

import classifier
import executor
import safety
import scanner
import target_request
import workflow
from models import Action, ExecutionResult, JournalEntry, Plan
from watch_monitor import WatchNotice, fingerprint


class AutoReview:
    def __init__(self, notices: list[WatchNotice], output_roots: list[str], *, source_roots: list[str] | None = None) -> None:
        if not notices or len({notice.source_root for notice in notices}) != 1:
            raise ValueError("한 Source의 감지 파일 묶음이 필요합니다")
        if any(notice.kind != "ready" or notice.file is None or notice.signature is None for notice in notices):
            raise ValueError("안정화된 파일만 분류할 수 있습니다")
        self.notices = copy.deepcopy(notices)
        self.source_root = notices[0].source_root
        self.outputs = output_roots[:]
        self.source_roots = (source_roots or [self.source_root])[:]
        self.submitted = False
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.request = None
        self.mapping: dict[str, str] = {}
        self.plans: list[Plan] = []
        self.pending: list[str] = []
        self.attempted = False
        self.finished = False
        self.action: Action = "symlink"
        self.execution_error = ""
        self.results: list[ExecutionResult] = []

    def check_files(self, file_ids: set[str] | None = None) -> None:
        if self.cancelled.is_set():
            raise ValueError("파일·설정 변경 또는 사용자 취소로 작업이 무효화되었습니다")
        for notice in self.notices:
            if file_ids is not None and notice.file["file_id"] not in file_ids:
                continue
            try:
                inspected = scanner.inspect_event_file(notice.source_root,
                                                      str(Path(notice.source_root) / notice.rel_path), recursive=True)
            except (OSError, ValueError) as error:
                self.cancelled.set()
                raise ValueError("감지한 파일에 더 이상 접근할 수 없습니다. 다시 검토하세요") from error
            if inspected is None or fingerprint(inspected[1]) != notice.signature:
                self.cancelled.set()
                raise ValueError("감지 후 파일이 변경되었습니다. 다시 감지하고 검토하세요")

    def prepare(self) -> None:
        self.check_files()
        files = [notice.file for notice in self.notices]
        self.request, self.mapping = target_request.build_target_request(self.source_root, files, self.outputs, [])
        self.check_files()

    def classify(self, endpoint: str, model: str, *, consent: bool, action: Action = "symlink") -> None:
        if consent is not True or self.request is None:
            raise ValueError("전송 내용을 검토하고 요청별 동의를 받아야 합니다")
        with self.lock:
            if self.submitted or self.finished or self.attempted:
                raise ValueError("이미 처리한 요청입니다. 새 검토 창에서 다시 요청하세요")
            self.submitted = True
        self.check_files()
        plans, pending = workflow.create_target_plans(
            self.source_root, self.outputs, [notice.file for notice in self.notices], request=self.request,
            reviewed_targets=self.mapping, action=action, endpoint=endpoint, model=model, cancelled=self.cancelled)
        self.check_files()
        self.plans, self.pending, self.action = plans, pending, action
        self.check_execution_support()

    def check_execution_support(self) -> None:
        self.execution_error = ""
        try:
            for plan in self.plans:
                safety.check_execution_support(plan)
        except (OSError, ValueError, RuntimeError) as error:
            self.execution_error = str(error)

    def approve(self, positions: list[tuple[int, int]], approved: bool) -> None:
        if self.cancelled.is_set() or self.attempted or self.finished:
            raise ValueError("현재 작업에서는 승인 상태를 변경할 수 없습니다")
        for plan_index, item_index in positions:
            self.plans[plan_index]["items"][item_index]["approved"] = approved

    def edit(self, plan_index: int, item_index: int, relative: str) -> None:
        self.check_files()
        if self.attempted or self.finished:
            raise ValueError("실행을 시도한 계획은 수정할 수 없습니다")
        classifier._validate_path(relative)
        plan = copy.deepcopy(self.plans[plan_index])
        target_id = next(key for key, path in self.mapping.items() if path == plan["output_root"])
        target = next(target for target in self.request["targets"] if target["target_id"] == target_id)
        parent = PurePosixPath(relative).parent.as_posix()
        if ("" if parent == "." else parent) not in target["output_dirs"]:
            raise ValueError("선택한 Target의 기존 하위 폴더 안에서 수정하세요")
        plan["items"][item_index]["target_rel_path"] = relative
        prepared = workflow.prepare_review(plan)
        self.check_files()
        self.plans[plan_index] = prepared
        for current in self.plans:
            for item in current["items"]:
                item["approved"] = False
        self.check_execution_support()

    def execute(self, journal_dir: str | dict[str, str], *, move_confirmed: bool = False) -> list[JournalEntry]:
        # 승인 버튼의 중복 클릭이나 다른 호출 경로에서도 한 번만 실행한다.
        with self.lock:
            self.check_files()
            if self.attempted or self.finished:
                raise ValueError("이미 실행을 시도한 계획입니다. 기록을 확인하세요")
            selected = [(index, [item for item in plan["items"] if item["approved"] is True])
                        for index, plan in enumerate(self.plans)]
            if not any(items for _, items in selected):
                raise ValueError("승인된 항목이 없습니다")
            if self.action == "move" and move_confirmed is not True:
                raise ValueError("실제 이동은 최종 경고 확인이 필요합니다")
            checked = [workflow.prepare_review(plan) for plan in self.plans]
            before = [[item["target_rel_path"] for item in plan["items"]] for plan in self.plans]
            after = [[item["target_rel_path"] for item in plan["items"]] for plan in checked]
            if before != after:
                self.plans = checked
                raise ValueError("목적지 충돌 상태가 변경되었습니다. 새 경로를 확인하고 다시 승인하세요")
            job_id = uuid.uuid4().hex
            jobs = []
            for index, items in selected:
                if not items:
                    continue
                plan = copy.deepcopy(self.plans[index])
                plan["items"] = copy.deepcopy(items)
                ids = {item["file_id"] for item in items}
                plan["files"] = [file for file in plan["files"] if file["file_id"] in ids]
                volume = Path(plan["output_root"]).anchor
                choice = journal_dir.get(volume.casefold(), "") if isinstance(journal_dir, dict) else journal_dir
                directory = Path(choice)
                if not directory.is_absolute() or not directory.is_dir():
                    raise ValueError(f"{volume} 드라이브에 기록을 저장할 기존 폴더를 선택하세요")
                directory = directory.resolve(strict=True)
                if directory.anchor.casefold() != volume.casefold():
                    raise ValueError(f"실행 기록은 Target과 같은 드라이브({volume})에 저장하세요")
                if any(directory.is_relative_to(Path(root).resolve(strict=True)) for root in self.source_roots):
                    raise ValueError("실행 기록은 Source 밖에 저장하세요")
                jobs.append((plan, str(directory / f"japa-{job_id}-{index}.jsonl")))
            # 알려진 실행 조건을 모든 Target에 대해 먼저 검사한다. 원자성은 Plan별이다.
            for plan, path in jobs:
                executor.validate_execution(plan, path)
                if self.action == "symlink":
                    safety.check_symlink_permission(plan["output_root"])
            self.results = [ExecutionResult(output_root=plan["output_root"], journal_path=path,
                                           job_id="", status="NOT_STARTED", entries=[], message="")
                            for plan, path in jobs]
            entries: list[JournalEntry] = []
            for (plan, path), result in zip(jobs, self.results):
                try:
                    self.check_files({file["file_id"] for file in plan["files"]})
                    self.attempted = True
                    committed = executor.execute_plan(plan, path, move_confirmed=move_confirmed)
                except Exception as error:
                    result["status"], result["message"] = "FAILED", str(error)
                    raise
                result.update(status="COMMITTED", entries=committed,
                              job_id=committed[0].get("job_id", "") if committed else "")
                entries.extend(committed)
            self.finished = True
            return entries

    def rollback(self, index: int) -> list[JournalEntry]:
        """성공한 Target의 기록만 기존 원복 엔진에 전달한다."""
        with self.lock:
            result = self.results[index]
            if result["status"] != "COMMITTED":
                raise ValueError("성공한 작업만 되돌릴 수 있습니다.")
            try:
                entries = executor.rollback_job(result["journal_path"])
            except Exception as error:
                result["message"] = str(error)
                raise
            result.update(status="ROLLED_BACK", entries=result["entries"] + entries, message="")
            return entries
