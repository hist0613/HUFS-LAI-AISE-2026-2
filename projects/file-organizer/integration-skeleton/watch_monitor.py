"""파일 시스템 이벤트를 안정화된 신규 파일로 변환한다. LLM·파일 이동은 호출하지 않는다."""

import hashlib
import math
import os
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import scanner
from models import ScannedFile


@dataclass
class WatchNotice:
    kind: Literal["ready", "invalidated", "error", "started", "stopped"]
    source_root: str = ""
    rel_path: str = ""
    file: ScannedFile | None = None
    message: str = ""
    signature: tuple[int, int, int, int] | None = None


@dataclass
class PendingFile:
    started: float
    changed: float
    signature: tuple[int, int, int, int] | None = None
    error: str = ""


def fingerprint(metadata: os.stat_result) -> tuple[int, int, int, int]:
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns


class FileMonitor:
    def __init__(self, source_roots: list[str], notices: queue.Queue, *, recursive: bool = False,
                 exclude_dirs: tuple[str, ...] = (), stable_seconds: float = 2.0,
                 check_interval: float = 0.2, max_wait: float = 120.0) -> None:
        if (not source_roots or any(not math.isfinite(value) or value <= 0
                                  for value in (stable_seconds, check_interval, max_wait))
                or max_wait <= stable_seconds):
            raise ValueError("감시 폴더와 양수 대기 시간을 지정하세요. 최대 대기는 안정화 시간보다 길어야 합니다")
        self.sources = source_roots[:]
        self.notices = notices
        self.recursive, self.exclude_dirs = recursive, exclude_dirs
        self.stable_seconds, self.interval, self.max_wait = stable_seconds, check_interval, max_wait
        self.events = queue.Queue()
        self.pending: dict[tuple[str, str], PendingFile] = {}
        self.completed: dict[tuple[str, str], tuple[int, int, int, int]] = {}
        self.invalidated: set[tuple[str, str]] = set()
        self.stopped = threading.Event()
        self.observer = None
        self.worker = None

    def enqueue(self, root: str, event: object) -> None:
        # Watchdog 콜백은 디스크 접근 없이 큐에 넣기만 한다.
        kind = event.event_type
        path = os.fsdecode(event.src_path)
        if event.is_directory:
            if kind in ("deleted", "moved") and Path(path) == Path(root):
                self.notices.put(WatchNotice("error", root, message="감시 Source가 삭제되거나 이동되었습니다"))
                self.stopped.set()
            return
        if kind in ("created", "modified", "deleted", "moved"):
            destination = os.fsdecode(event.dest_path) if kind == "moved" else ""
            self.events.put((kind, root, path, destination))

    def start(self) -> None:
        if self.observer is not None:
            raise RuntimeError("감시는 이미 시작되었습니다. 재시작 시 새 감시 객체를 사용하세요")
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer
        roots: list[str] = []
        for value in self.sources:
            path = Path(value)
            if not path.is_absolute():
                raise ValueError("Source는 절대 경로여야 합니다")
            path = path.resolve(strict=True)
            if not path.is_dir() or any(path.is_relative_to(Path(other)) or Path(other).is_relative_to(path) for other in roots):
                raise ValueError("Source는 존재하며 서로 중첩되지 않는 폴더여야 합니다")
            roots.append(str(path))
        for value in self.exclude_dirs:
            scanner._excluded_path(value)
        self.sources = roots
        self.observer = Observer()
        try:
            for root in roots:
                handler = FileSystemEventHandler()
                handler.on_any_event = lambda event, source=root: self.enqueue(source, event)
                self.observer.schedule(handler, root, recursive=self.recursive)
            self.observer.start()
            self.worker = threading.Thread(target=self.run, daemon=True, name="japa-file-stability")
            self.worker.start()
        except Exception:
            self.stop()
            raise

    def is_running(self) -> bool:
        return bool(not self.stopped.is_set() and self.observer and self.observer.is_alive()
                    and self.worker and self.worker.is_alive())

    def stop(self) -> None:
        self.stopped.set()
        if self.observer is not None:
            self.observer.stop()
            if self.observer.ident is not None:
                self.observer.join(timeout=3)
        if self.worker is not None:
            self.worker.join(timeout=3)
        if ((self.observer is not None and self.observer.is_alive())
                or (self.worker is not None and self.worker.is_alive())):
            raise RuntimeError("감시 종료가 지연되고 있습니다")
        self.pending.clear()

    def run(self) -> None:
        try:
            while not self.stopped.wait(self.interval):
                self.step(time.monotonic())
        except Exception as error:
            self.notices.put(WatchNotice("error", message=f"감시 처리 실패: {error}"))
            self.stopped.set()

    def key(self, root: str, path: str) -> tuple[str, str] | None:
        try:
            relative = Path(path).relative_to(root).as_posix()
            scanner._excluded_path(relative)
        except ValueError:
            return None
        name = Path(path).name.casefold()
        if name.startswith("~$") or name.endswith((".crdownload", ".part", ".partial", ".download", ".tmp", ".temp")):
            return None
        return root, relative

    def discard(self, key: tuple[str, str]) -> None:
        if key in self.pending or key in self.completed:
            self.notices.put(WatchNotice("invalidated", *key, message="파일이 삭제되거나 이동되었습니다"))
        self.pending.pop(key, None)
        self.completed.pop(key, None)
        self.invalidated.discard(key)

    def step(self, now: float) -> None:
        # 크기·수정 시각의 정지는 완료 추정이다. 이후 변경은 무효화하며 실행 전 재검증도 필요하다.
        for _ in range(1000):
            try:
                kind, root, path, destination = self.events.get_nowait()
            except queue.Empty:
                break
            key = self.key(root, path)
            if kind in ("deleted", "moved"):
                if key is not None:
                    self.discard(key)
                key = self.key(root, destination) if kind == "moved" else None
            if key is None:
                continue
            if kind == "modified":
                if key in self.pending:
                    self.pending[key].changed = now
                elif key in self.completed:
                    self.pending[key] = PendingFile(now, now)
                continue  # 감시 시작 전 파일의 수정은 신규 파일로 분류하지 않는다.
            self.pending.setdefault(key, PendingFile(now, now))
        # 전체 디렉터리를 재탐색하지 않고 이벤트로 등록된 파일만 상태를 확인한다.
        for key, pending in list(self.pending.items()):
            root, relative = key
            path = Path(root) / relative
            try:
                inspected = scanner.inspect_event_file(root, str(path), recursive=self.recursive, exclude_dirs=self.exclude_dirs)
                if inspected is None:
                    if key in self.completed:
                        self.discard(key)
                    else:
                        del self.pending[key]
                    continue
                file, metadata = inspected
                signature = fingerprint(metadata)
                if signature == self.completed.get(key) and key not in self.invalidated:
                    del self.pending[key]
                    continue
                if key in self.completed and key not in self.invalidated:
                    self.invalidated.add(key)
                    self.notices.put(WatchNotice("invalidated", *key, message="파일 변경 · 다시 안정화하는 중"))
                if now - pending.started >= self.max_wait:
                    raise TimeoutError(pending.error or "파일이 제한 시간 안에 안정화되지 않았습니다")
                if signature != pending.signature:
                    pending.signature, pending.changed = signature, now
                elif now - pending.changed >= self.stable_seconds:
                    # 권한/Windows 공유 잠금만 확인한다. 본문은 읽지 않는다.
                    with path.open("rb"):
                        pass
                    if fingerprint(path.lstat()) != signature:
                        pending.signature = None
                        continue
                    file["file_id"] = "f_" + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:16]
                    file["selected"] = True
                    self.completed[key] = signature
                    self.invalidated.discard(key)
                    del self.pending[key]
                    self.notices.put(WatchNotice("ready", root, relative, file, signature=signature))
            except FileNotFoundError:
                self.discard(key)
            except (OSError, ValueError) as error:
                pending.error = str(error)
                if now - pending.started >= self.max_wait:
                    del self.pending[key]
                    self.notices.put(WatchNotice("error", root, relative, message=f"파일 처리 보류: {error}"))
