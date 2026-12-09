"""공유 연결 코드. CLI/GUI는 같은 함수를 쓰고 분류 알고리즘을 갖지 않는다."""

from pathlib import Path
from threading import Event

import classifier
import content
import planner
import safety
import target_request
from models import Action, LLMRequest, MultiTargetRequest, Plan, ScannedFile


def create_plan(
    source_root: str,
    output_root: str,
    files: list[ScannedFile],
    *,
    request: LLMRequest,
    action: Action = "symlink",
    endpoint: str = "",
    model: str = ""
) -> Plan:
    """선택 파일 -> 미승인 계획. LLM request는 전송 동의 후에만 전달한다.

    rules/method 인자 없이 LLM만 호출한다. CLI/GUI는 요청별 전송 동의를 먼저 받는다.
    safety는 읽기 전용 경계를 검사한다. TxF 지원 여부는 실행 단계에서 검사한다.
    """
    safety.validate_roots(source_root, output_root)
    if action not in ("symlink", "move"):
        raise ValueError("지원하지 않는 실행 방식")
    selected = [file for file in files if file["selected"] is True]
    reviewed_files = [content.request_metadata(file) for file in selected]
    if request is None or request["files"] != reviewed_files:
        raise ValueError("전송을 승인한 요청과 현재 선택 파일이 일치해야 합니다")
    items = classifier.classify_llm(request, endpoint=endpoint, model=model)
    plan: Plan = {
        "source_root": source_root,
        "output_root": output_root,
        "files": selected,
        "items": [{**item, "action": action, "approved": False} for item in items],
    }
    return prepare_review(plan)


def prepare_review(plan: Plan) -> Plan:
    """초안/수정/불러온 계획 -> 경로·충돌을 재검사한 미승인 계획.

    실행 환경이 없어도 경로·이름을 검토할 수 있다. 이후 화면에서 최종 승인한다.
    """
    unapproved: Plan = {**plan, "items": [{**item, "approved": False} for item in plan["items"]]}
    safety.validate_plan(unapproved)
    prepared = planner.resolve_conflicts(unapproved)
    safety.validate_plan(prepared)
    return prepared


def create_target_plans(source_root: str, output_roots: list[str], files: list[ScannedFile], *,
                        request: MultiTargetRequest, reviewed_targets: dict[str, str],
                        action: Action = "symlink", endpoint: str = "",
                        model: str = "", cancelled: Event | None = None) -> tuple[list[Plan], list[str]]:
    """전송 동의된 요청 -> Target별 미승인 Plan과 분류 보류 ID. 파일 실행은 하지 않는다.

    reviewed_targets는 요청 검토 시 보관한 로컬 ID/절대 경로 매핑이며 서버에 보내지 않는다.
    여러 Source는 각각 호출하며 실행은 직렬 큐에서 재검증해야 한다. safety 구현은
    기존 담당 모듈을 사용한다. 새로운 Target ID는 Plan에 넣지 않고 output_root로 해석한다.
    """
    if action not in ("symlink", "move"):
        raise ValueError("지원하지 않는 실행 방식")
    current, mapping = target_request.build_target_request(source_root, files, output_roots, request["excerpts"])
    source_root = str(Path(source_root).resolve(strict=True))
    if request != current or reviewed_targets != mapping:
        raise ValueError("선택 파일 또는 Target 후보가 변경되었습니다. 다시 검토하고 전송에 동의하세요")
    for output_root in mapping.values():
        safety.validate_roots(source_root, output_root)
    if cancelled is not None and cancelled.is_set():
        raise ValueError("분류 요청이 취소되었습니다")
    groups = classifier.classify_targets(request, endpoint=endpoint, model=model)
    if cancelled is not None and cancelled.is_set():
        raise ValueError("취소된 요청의 응답은 사용하지 않습니다")
    selected = {file["file_id"]: file for file in files if file["selected"]}
    plans: list[Plan] = []
    assigned: set[str] = set()
    for target_id, items in groups.items():
        plan: Plan = {"source_root": source_root, "output_root": mapping[target_id],
                      "files": [selected[item["file_id"]] for item in items],
                      "items": [{**item, "action": action, "approved": False} for item in items]}
        plans.append(prepare_review(plan))
        assigned.update(item["file_id"] for item in items)
    return plans, [file_id for file_id in selected if file_id not in assigned]
