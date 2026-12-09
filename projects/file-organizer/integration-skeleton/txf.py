"""Windows TxF 호출. 모든 핸들은 커밋/취소 전에 닫는다."""

import ctypes
import os
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import Any

if os.name == "nt":
    try:
        import ntsecuritycon as rights
        import pywintypes
        import win32api
        import win32con
        import win32file as fs
        import win32transaction as ktm
    except ImportError:
        ktm = None


def require_windows() -> None:
    if os.name != "nt":
        raise OSError("이 실행 엔진은 Windows 로컬 NTFS에서만 사용할 수 있습니다.")
    if ktm is None:
        raise RuntimeError("Windows Python에 pywin32를 설치해주세요.")


def check_volume(path: Path) -> None:
    require_windows()
    _, _, _, flags, name = win32api.GetVolumeInformation(path.anchor)
    if name != "NTFS" or not flags & 0x00200000:  # FILE_SUPPORTS_TRANSACTIONS
        raise ValueError(f"TxF를 지원하는 로컬 NTFS 볼륨이 필요합니다: {path.anchor}")


@contextmanager
def transaction() -> Iterator[Any]:
    require_windows()
    try:
        with closing(ktm.CreateTransaction()) as tx:
            try:
                yield tx
                ktm.CommitTransaction(tx)
            except BaseException:
                try:
                    ktm.RollbackTransaction(tx)
                except pywintypes.error as abort:
                    if abort.winerror not in (6701, 6704):  # inactive/already aborted
                        raise
                raise
    except pywintypes.error as exc:
        detail = exc.strerror
        if exc.winerror in (5, 32, 33, 1314, 6800):
            detail += " 파일을 사용하는 프로그램을 닫거나 Windows 권한을 확인해주세요."
        raise ctypes.WinError(exc.winerror, detail) from exc


def open_handle(path: Path, tx: Any, access: int, share: int, disposition: int = 3) -> Any:
    flags = fs.FILE_FLAG_OPEN_REPARSE_POINT | win32con.FILE_FLAG_BACKUP_SEMANTICS
    return fs.CreateFileW(str(path), access, share, None, disposition, flags, None, tx)


def open_entry(path: Path, tx: Any, *, remove: bool = False) -> Any:
    access = rights.FILE_READ_ATTRIBUTES
    if remove:
        access |= rights.DELETE
    return open_handle(path, tx, access, fs.FILE_SHARE_READ | fs.FILE_SHARE_DELETE)


def identity(handle: Any) -> list[int]:
    info = fs.GetFileInformationByHandle(handle)
    return [info[4], info[8], info[9]]  # volume serial, file index high/low


def pin_dirs(
    path: Path,
    tx: Any,
    locks: ExitStack,
    *,
    create_under: Path | None = None,
    created: dict[str, list[int]] | None = None,
) -> None:
    """각 부모를 링크 자체로 열고 이름 변경을 막은 채 다음 구성요소를 연다."""
    for directory in (*reversed(path.parents), path):
        try:
            handle = open_handle(directory, tx, rights.FILE_READ_ATTRIBUTES, fs.FILE_SHARE_READ | fs.FILE_SHARE_WRITE)
        except pywintypes.error as exc:
            if exc.winerror not in (2, 3) or create_under is None or not directory.is_relative_to(create_under):
                raise
            fs.CreateDirectoryExW(None, str(directory), Transaction=tx)
            handle = open_handle(directory, tx, rights.FILE_READ_ATTRIBUTES, fs.FILE_SHARE_READ | fs.FILE_SHARE_WRITE)
            locks.enter_context(closing(handle))
            if created is not None:
                created[str(directory)] = identity(handle)
        else:
            locks.enter_context(closing(handle))
        attrs = fs.GetFileInformationByHandle(handle)[0]
        if not attrs & 0x10 or attrs & 0x400:
            raise ValueError(f"일반 디렉터리만 사용할 수 있습니다: {directory}")
