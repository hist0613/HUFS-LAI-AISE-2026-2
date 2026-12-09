"""사용자 설정 폴더의 OS 잠금과 고정 명령 파일로 GUI 프로세스 하나를 유지한다."""

import errno
import os
from pathlib import Path
from typing import BinaryIO

import folder_config


class AppSession:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or folder_config.config_path().parent / "session"
        self.stream: BinaryIO | None = None

    def acquire(self) -> bool:
        if self.stream is not None:
            raise RuntimeError("이미 세션 잠금을 보유하고 있습니다")
        self.directory.mkdir(parents=True, exist_ok=True)
        stream = (self.directory / "instance.lock").open("a+b")
        try:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            stream.close()
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                return False
            raise
        self.stream = stream
        # 이전 프로세스가 비정상 종료한 경우 남은 요청은 새 세션에 적용하지 않는다.
        try:
            self.commands()
        except OSError:
            self.close()
            raise
        return True

    def send(self, command: str) -> None:
        if command not in ("show", "background", "quit"):
            raise ValueError("지원하지 않는 세션 명령입니다")
        (self.directory / (command + ".request")).touch()

    def commands(self) -> list[str]:
        if self.stream is None:
            raise RuntimeError("세션 소유자만 명령을 소비할 수 있습니다")
        commands = []
        for command in ("quit", "background", "show"):
            try:
                (self.directory / (command + ".request")).unlink()
            except FileNotFoundError:
                continue
            commands.append(command)
        return commands

    def close(self) -> None:
        if self.stream is not None:
            # 잠금 파일을 삭제하면 다른 inode를 잠글 수 있으므로 파일은 유지한다.
            self.stream.close()
            self.stream = None
