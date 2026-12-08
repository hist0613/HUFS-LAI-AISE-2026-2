"""Role A: 파일 탐색. 선택 UI, 분류, 파일 변경은 하지 않는다."""

import os
import stat
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

from models import ScannedFile

_EXCLUDED_ATTRIBUTES = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT


def _excluded_path(path: str) -> Path:
    if (
        "\\" in path
        or "\x00" in path
        or PureWindowsPath(path).drive
        or any(part in ("", ".", "..") for part in path.split("/"))
    ):
        raise ValueError(f"제외 폴더는 원본 기준 상대 경로여야 합니다: {path!r}")
    return Path(path)


def scan_files(
    source_root: str, *, max_depth: int | None = None, exclude_dirs: tuple[str, ...] = ()
) -> list[ScannedFile]:
    """절대 원본 경로 -> 파일 목록. rel_path는 '/' 상대 경로, selected=False.

    TODO: 숨김/시스템/.git 제외, 심링크 디렉터리 미추적, 안정적인 ID 부여.
    TODO: 루트 파일 깊이=0, None=무제한, 음수는 ValueError.
    exclude_dirs는 원본 기준 상대 디렉터리. 사용자 제외는 이 옵션 하나로 제공.
    """
    if max_depth is not None and (type(max_depth) is not int or max_depth < 0):
        raise ValueError("max_depth는 0 이상의 정수 또는 None이어야 합니다.")
    root = Path(source_root)
    if not root.is_absolute():
        raise ValueError("원본 루트는 절대 경로여야 합니다.")
    excluded = {_excluded_path(path) for path in exclude_dirs}
    root = root.resolve(strict=True)
    pending = [(root, 0)]
    files: list[ScannedFile] = []

    while pending:
        directory, depth = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                # .git, .DS_Store, 숨김 이름과 desktop.ini를 건너뛴다.
                if entry.name.startswith(".") or entry.name.casefold() == "desktop.ini":
                    continue
                path = Path(entry.path)
                relative = path.relative_to(root)
                if "\\" in entry.name or PureWindowsPath(relative.as_posix()).drive:
                    continue
                metadata = entry.stat(follow_symlinks=False)
                # Windows 숨김·시스템 속성과 정션 등 재분석 지점도 제외한다.
                if getattr(metadata, "st_file_attributes", 0) & _EXCLUDED_ATTRIBUTES:
                    continue
                if stat.S_ISDIR(metadata.st_mode):
                    if relative not in excluded and (max_depth is None or depth < max_depth):
                        pending.append((path, depth + 1))
                elif stat.S_ISREG(metadata.st_mode):
                    mtime = datetime.fromtimestamp(metadata.st_mtime, timezone.utc)
                    files.append(
                        ScannedFile(
                            file_id="",
                            rel_path=relative.as_posix(),
                            name=entry.name,
                            ext=path.suffix.lower(),
                            size_bytes=metadata.st_size,
                            mtime=mtime.isoformat(timespec="seconds").replace("+00:00", "Z"),
                            selected=False,
                        )
                    )

    files.sort(key=lambda file: file["rel_path"])
    for number, file in enumerate(files, start=1):
        file["file_id"] = f"f_{number:04d}"
    return files
