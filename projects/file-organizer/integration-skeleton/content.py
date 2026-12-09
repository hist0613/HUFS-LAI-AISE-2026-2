"""Role A: 사용자가 허용한 문서의 앞부분만 추출하고 LLM 입력을 구성한다."""

import os
import stat
from pathlib import Path

from models import Excerpt, LLMRequest, ScannedFile


def extract_excerpts(
    source_root: str, files: list[ScannedFile], *, allowed_ids: list[str], max_chars: int
) -> list[Excerpt]:
    """선택 파일 중 허용 ID -> TXT/MD/PDF/DOCX 앞부분. max_chars는 파일당 양수.

    TODO: 명시적으로 허용한 파일만 읽기. 미허용 파일은 결과에도 넣지 않는다.
    암호/읽기 불가/지원하지 않는 형식은 text='', error=사유로 반환한다.
    성공은 error=None. allowed_ids에 미선택/없는 ID가 있으면 ValueError.
    """
    raise NotImplementedError("TODO: extract_excerpts")


def _relative_path(value: str) -> None:
    if (not isinstance(value, str) or any(c in value for c in ("\\", ":", "\x00"))
            or any(part.strip() in ("", ".", "..") for part in value.split("/"))):
        raise ValueError("전송할 경로는 /로 구분한 상대 경로여야 합니다")


def _target_directories(output_root: str) -> list[str]:
    """Target 안의 디렉터리 이름만 읽는다. 링크·정션·숨김·시스템 항목은 제외한다."""
    root = Path(output_root)
    if not root.is_absolute():
        raise ValueError("Target 루트는 절대 경로여야 합니다")
    root = root.resolve(strict=True)
    pending = [root]
    result: list[str] = []
    excluded = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
    while pending:
        directory = pending.pop()
        metadata = directory.lstat()
        if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & excluded:
            continue
        if not stat.S_ISDIR(metadata.st_mode) or not directory.resolve(strict=True).is_relative_to(root):
            raise ValueError("Target 내부의 유효한 디렉터리가 아닙니다")
        if directory != root:
            result.append(directory.relative_to(root).as_posix())
        # 탐색 실패를 빈 결과로 숨기지 않는다. 호출부에서 오류를 사용자에게 표시한다.
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.startswith(".") or entry.name.casefold() == "desktop.ini":
                    continue
                metadata = entry.stat(follow_symlinks=False)
                if not stat.S_ISDIR(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & excluded:
                    continue
                _relative_path(entry.name)
                pending.append(Path(entry.path))
    return sorted(result)


def build_llm_request(files: list[ScannedFile], output_root: str, excerpts: list[Excerpt]) -> LLMRequest:
    """기존 규약의 선택 메타데이터·상대 폴더·허용된 발췌만 구성한다.

    파일 본문을 직접 읽거나 서버에 전송하지 않는다. 호출부가 본문 동의를 받은
    발췌만 전달해야 하며, 반환된 요청을 검토한 뒤 별도로 전송 동의를 받아야 한다.
    """
    selected: list[ScannedFile] = []
    seen: set[str] = set()
    for file in files:
        file_id = file["file_id"]
        if not isinstance(file_id, str) or not file_id.strip() or file_id in seen:
            raise ValueError("비어 있거나 중복된 file_id입니다")
        seen.add(file_id)
        if file["selected"] is not True:
            continue
        _relative_path(file["rel_path"])
        if file["name"] != file["rel_path"].rsplit("/", 1)[-1]:
            raise ValueError("파일명과 상대 경로가 일치하지 않습니다")
        # 추가된 개인 경로 등의 필드는 요청에 복사하지 않는다.
        selected.append({key: file[key] for key in ScannedFile.__required_keys__})
    selected_ids = {file["file_id"] for file in selected}
    seen.clear()
    permitted: list[Excerpt] = []
    for excerpt in excerpts:
        file_id = excerpt["file_id"]
        if file_id not in selected_ids or file_id in seen:
            raise ValueError("발췌 ID가 미등록, 미선택 또는 중복입니다")
        seen.add(file_id)
        if excerpt["error"] is not None:
            continue
        if not isinstance(excerpt["text"], str):
            raise ValueError("발췌 본문은 문자열이어야 합니다")
        permitted.append({"file_id": file_id, "text": excerpt["text"], "error": None})
    return {"files": selected, "output_dirs": _target_directories(output_root), "excerpts": permitted}
