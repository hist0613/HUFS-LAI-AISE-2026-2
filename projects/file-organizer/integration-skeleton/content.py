"""Role A: 사용자가 허용한 문서의 앞부분만 추출하고 LLM 입력을 구성한다."""

import errno
import os
import stat
from collections.abc import Iterable
from pathlib import Path, PureWindowsPath
from zipfile import BadZipFile

from models import Excerpt, LLMRequest, ScannedFile


def _absolute_root(value: str) -> Path:
    root = Path(value)
    if not root.is_absolute():
        raise ValueError("루트는 절대 경로여야 합니다.")
    return root


def _is_relative_path(path: str) -> bool:
    parts = path.split("/")
    return (
        "\\" not in path
        and "\x00" not in path
        and not PureWindowsPath(path).drive
        and all(part not in ("", ".", "..") for part in parts)
        and (os.name != "nt" or (":" not in path and not any(part.endswith((".", " ")) for part in parts)))
    )


def _is_link(metadata: os.stat_result) -> bool:
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _document_path(root: Path, relative: str) -> Path:
    if not _is_relative_path(relative):
        raise ValueError(f"본문 경로는 원본 기준 상대 경로여야 합니다: {relative!r}")
    path = root
    for part in relative.split("/"):
        path /= part
        metadata = path.lstat()
        if _is_link(metadata):
            raise ValueError(f"본문 경로에 심링크 또는 정션이 포함되어 있습니다: {relative!r}")
    if not stat.S_ISREG(metadata.st_mode):
        raise OSError("일반 파일이 아닙니다.")
    return path


def _join_excerpt(blocks: Iterable[str], max_chars: int) -> str:
    parts = []
    remaining = max_chars
    for block in blocks:
        if not block:
            continue
        if parts:
            parts.append("\n")
            remaining -= 1
        prefix = block[:remaining]
        parts.append(prefix)
        remaining -= len(prefix)
        if remaining == 0:
            break
    return "".join(parts)


def _read_pdf(path: Path, max_chars: int) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    with path.open("rb") as stream:
        try:
            reader = PdfReader(stream)
            if not reader.is_encrypted:
                return _join_excerpt((page.extract_text().rstrip("\n") for page in reader.pages), max_chars)
        except (PdfReadError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("PDF 구조 또는 본문을 읽을 수 없습니다.") from exc
    raise ValueError("암호화된 PDF입니다.")


def _read_docx(path: Path, max_chars: int) -> str:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph
    from lxml.etree import XMLSyntaxError

    with path.open("rb") as stream:
        try:
            document = Document(stream)
            body = document.element.find(qn("w:body"))
            if document.element.tag != qn("w:document") or body is None:
                raise ValueError("DOCX 본문 구조가 없습니다.")
            # 본문 및 표 안의 문단을 XML 문서 순서대로 한 번씩 읽는다.
            paragraphs = body.iter(qn("w:p"))
            return _join_excerpt((Paragraph(paragraph, document).text for paragraph in paragraphs), max_chars)
        except (BadZipFile, XMLSyntaxError, KeyError, RuntimeError, ValueError) as exc:
            raise ValueError("손상되었거나 암호로 보호된 DOCX입니다.") from exc


def _read_document(path: Path, max_chars: int) -> str:
    extension = path.suffix.lower()
    if extension in {".txt", ".md"}:
        with path.open(encoding="utf-8-sig") as stream:
            return stream.read(max_chars)
    if extension == ".pdf":
        text = _read_pdf(path, max_chars)
        if not text:
            raise ValueError("PDF에서 추출할 텍스트를 찾지 못했습니다.")
        return text
    if extension == ".docx":
        return _read_docx(path, max_chars)
    raise ValueError("지원하는 본문 형식은 TXT, MD, PDF, DOCX입니다.")


def extract_excerpts(
    source_root: str, files: list[ScannedFile], *, allowed_ids: list[str], max_chars: int
) -> list[Excerpt]:
    """선택 파일 중 허용 ID -> TXT/MD/PDF/DOCX 앞부분. max_chars는 파일당 양수.

    TODO: 명시적으로 허용한 파일만 읽기. 미허용 파일은 결과에도 넣지 않는다.
    암호/읽기 불가/지원하지 않는 형식은 text='', error=사유로 반환한다.
    성공은 error=None. allowed_ids에 미선택/없는 ID가 있으면 ValueError.
    """
    if type(max_chars) is not int or max_chars <= 0:
        raise ValueError("max_chars는 양의 정수여야 합니다.")
    root = _absolute_root(source_root)
    # 본문을 열기 전에 허용 ID와 선택 파일의 대응을 확인한다.
    allowed = set(allowed_ids)
    selected = [file for file in files if file["selected"] and file["file_id"] in allowed]
    if len(selected) != len(allowed) or {file["file_id"] for file in selected} != allowed:
        raise ValueError("허용 ID는 선택한 파일과 각각 하나씩 일치해야 합니다.")
    if not selected:
        return []
    root = root.resolve(strict=True)
    if not stat.S_ISDIR(root.stat().st_mode):
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(root))

    excerpts = []
    for file in selected:
        excerpt = Excerpt(file_id=file["file_id"], text="", error=None)
        try:
            path = _document_path(root, file["rel_path"])
        except OSError as exc:
            excerpt["error"] = f"파일에 접근할 수 없습니다 ({type(exc).__name__})."
        else:
            try:
                excerpt["text"] = _read_document(path, max_chars)
            except UnicodeError:
                excerpt["error"] = "UTF-8 텍스트를 읽을 수 없습니다."
            except ImportError:
                excerpt["error"] = "PDF/DOCX 본문 추출 패키지가 필요합니다."
            except OSError as exc:
                excerpt["error"] = f"본문을 읽을 수 없습니다 ({type(exc).__name__})."
            except ValueError as exc:
                excerpt["error"] = str(exc)
        excerpts.append(excerpt)
    return excerpts


def _output_directories(root: Path) -> list[str]:
    try:
        root = root.resolve(strict=True)
    except FileNotFoundError:
        return []
    pending = [root]
    directories = []
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                metadata = entry.stat(follow_symlinks=False)
                if not stat.S_ISDIR(metadata.st_mode) or _is_link(metadata):
                    continue
                path = Path(entry.path)
                relative = path.relative_to(root).as_posix()
                if _is_relative_path(relative):
                    directories.append(relative)
                    pending.append(path)
    return sorted(directories)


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
    selected_ids: set[str] = set()
    for file in files:
        file_id = file["file_id"]
        if not isinstance(file_id, str) or not file_id.strip() or file_id in seen:
            raise ValueError("비어 있거나 중복된 file_id입니다")
        seen.add(file_id)

        if file["selected"] is not True:
            continue

        relative = file["rel_path"]
        if not _is_relative_path(relative) or file["name"] != relative.rsplit("/", 1)[-1]:
            raise ValueError(f"선택 파일의 상대 경로 또는 파일명이 잘못되었습니다: {relative!r}")

        selected_ids.add(file_id)
        # 권한이나 개인 경로 등 추가 필드는 요청에 복사하지 않는다.
        selected.append(
            ScannedFile(
                file_id=file_id,
                rel_path=relative,
                name=file["name"],
                ext=file["ext"],
                size_bytes=file["size_bytes"],
                mtime=file["mtime"],
                selected=True,
            )
        )

    approved: list[Excerpt] = []
    excerpt_ids: set[str] = set()
    for excerpt in excerpts:
        # 실패한 본문 결과도 선택 ID와 대조한 다음 요청에서 제외한다.
        file_id = excerpt["file_id"]
        if file_id not in selected_ids or file_id in excerpt_ids:
            raise ValueError(f"본문 ID가 선택 파일과 일대일로 일치하지 않습니다: {file_id!r}")
        excerpt_ids.add(file_id)

        if excerpt["error"] is not None:
            continue
        if not isinstance(excerpt["text"], str):
            raise ValueError("발췌 본문은 문자열이어야 합니다")

        approved.append(Excerpt(file_id=file_id, text=excerpt["text"], error=None))

    return {
        "files": selected,
        "output_dirs": _output_directories(_absolute_root(output_root)),
        "excerpts": approved,
    }
