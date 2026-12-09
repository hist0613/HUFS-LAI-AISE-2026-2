"""공유 연결 코드. CLI/GUI는 같은 함수를 쓰고 분류 알고리즘을 갖지 않는다."""

import classifier
import planner
import safety
from models import Action, LLMRequest, Plan, ScannedFile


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
    실제 API 호출과 safety 내부 검증은 아직 담당 모듈에서 구현해야 한다.
    """
    safety.validate_roots(source_root, output_root)
    if action not in ("symlink", "move"):
        raise ValueError("지원하지 않는 실행 방식")
    selected = [file for file in files if file["selected"] is True]
    # 파일 권한은 로컬 계획의 정보이며 검토·전송한 메타데이터에서 제외한다.
    reviewed_files = [
        {key: value for key, value in file.items() if key != "permissions"}
        for file in selected
    ]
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

    TODO(담당 모듈): safety 검증 본체. 이후 화면에서 최종 승인한다.
    """
    unapproved: Plan = {**plan, "items": [{**item, "approved": False} for item in plan["items"]]}
    safety.validate_plan(unapproved)
    prepared = planner.resolve_conflicts(unapproved)
    safety.validate_plan(prepared)
    return prepared
