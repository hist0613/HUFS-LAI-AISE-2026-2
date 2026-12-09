"""여러 Target의 분류 후보를 구성한다. 절대 경로 매핑은 로컬에만 둔다."""

from pathlib import Path

import content
import folder_config
from models import Excerpt, MultiTargetRequest, ScannedFile, TargetSpec


def build_target_request(source_root: str, files: list[ScannedFile], output_roots: list[str],
                         excerpts: list[Excerpt]) -> tuple[MultiTargetRequest, dict[str, str]]:
    """전송 전 검토용 요청과 로컬 Target 매핑. 본문 읽기·네트워크 호출은 하지 않는다."""
    config = folder_config.validate_folder_lists([source_root], output_roots)
    roots = [Path(path) for path in config["output_roots"]]
    targets: list[TargetSpec] = []
    mapping: dict[str, str] = {}
    for index, root in enumerate(roots, 1):
        target_id = f"t_{index:04d}"
        prepared = content.build_llm_request(files, str(root), excerpts)
        # 중첩된 Target의 영역은 가장 구체적인 Target에만 제공한다.
        nested = [other for other in roots if other != root and other.is_relative_to(root)]
        directories = [directory for directory in ["", *prepared["output_dirs"]]
                       if not any((root / directory).is_relative_to(other) for other in nested)]
        targets.append({"target_id": target_id, "name": root.name or f"Target {index}",
                        "output_dirs": directories})
        mapping[target_id] = str(root)
    request: MultiTargetRequest = {"files": prepared["files"], "targets": targets, "excerpts": prepared["excerpts"]}
    return request, mapping
