"""감시 기본 폴더 설정. 파일 실행용 safety 검증과 전송 동의를 대신하지 않는다."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict


class FolderConfig(TypedDict):
    source_root: str
    output_root: str


def config_path() -> Path:
    """개인 경로는 저장소 밖의 사용자 설정 디렉터리에 저장한다."""
    if os.name == "nt":
        configured = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        base = configured if configured.is_absolute() else Path.home() / "AppData" / "Local"
    else:
        configured = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        base = configured if configured.is_absolute() else Path.home() / ".config"
    return base / "JAPA" / "folders.json"


def validate_folders(source_root: str, output_root: str) -> FolderConfig:
    """설정 저장 시 존재·중첩을 확인한다. 실제 작업 전 safety 검증은 별도다."""
    roots: list[Path] = []
    for value in (source_root, output_root):
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise ValueError("폴더 경로 문자열이 필요합니다")
        path = Path(value)
        if not path.is_absolute():
            raise ValueError("폴더는 절대 경로로 지정하세요")
        path = path.resolve(strict=True)
        if not path.is_dir():
            raise ValueError("존재하는 폴더를 선택하세요")
        roots.append(path)
    source, output = roots
    if source.is_relative_to(output) or output.is_relative_to(source):
        raise ValueError("Source와 Target은 같거나 서로 포함될 수 없습니다")
    return {"source_root": str(source), "output_root": str(output)}


def load_config(path: Path | None = None) -> FolderConfig | None:
    """설정 없음은 None, 손상은 ValueError, 접근 실패는 OSError로 알린다."""
    path = config_path() if path is None else path
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeError as error:
        raise ValueError("폴더 설정 파일은 UTF-8이어야 합니다") from error
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise ValueError("폴더 설정 파일이 손상되었습니다. 다시 설정하거나 초기화하세요") from error
    if not isinstance(data, dict) or set(data) != {"source_root", "output_root"}:
        raise ValueError("폴더 설정 형식이 잘못되었습니다")
    return validate_folders(data["source_root"], data["output_root"])


def save_config(source_root: str, output_root: str, *, path: Path | None = None) -> FolderConfig:
    """검증 후 임시 파일을 교체하여 기존 설정을 보존한다. 지정 폴더는 만들지 않는다."""
    config = validate_folders(source_root, output_root)
    _write_config(config, path)
    return config


def _write_config(config: dict, path: Path | None) -> None:
    path = config_path() if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(config, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def reset_config(path: Path | None = None) -> None:
    """저장된 설정만 지운다. Source/Target 및 내부 파일에는 접근하지 않는다."""
    (config_path() if path is None else path).unlink(missing_ok=True)


class MultiFolderConfig(TypedDict):
    source_roots: list[str]
    output_roots: list[str]


def validate_folder_lists(source_roots: list[str], output_roots: list[str]) -> MultiFolderConfig:
    """Source 중첩은 중복 감시 방지를 위해 차단하고 Target끼리의 중첩은 허용한다."""
    for roots in (source_roots, output_roots):
        if not isinstance(roots, list) or not roots or any(not isinstance(root, str) for root in roots):
            raise ValueError("Source와 Target은 각각 하나 이상의 폴더 목록이어야 합니다")
    sources, targets = [], []
    for source in source_roots:
        normalized = validate_folders(source, output_roots[0])["source_root"]
        if any(Path(normalized).is_relative_to(Path(other)) or Path(other).is_relative_to(Path(normalized))
               for other in sources):
            raise ValueError("Source끼리는 중복되거나 서로 포함될 수 없습니다")
        sources.append(normalized)
    for target in output_roots:
        for source in sources:
            normalized = validate_folders(source, target)["output_root"]
        if Path(normalized) in [Path(other) for other in targets]:
            raise ValueError("같은 Target을 중복 등록할 수 없습니다")
        targets.append(normalized)
    return {"source_roots": sources, "output_roots": targets}


def load_folder_lists(path: Path | None = None) -> MultiFolderConfig | None:
    """이전 단일 폴더 설정은 메모리에서 목록으로 변환한다. 파일은 저장 시에만 갱신한다."""
    path = config_path() if path is None else path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError) as error:
        raise ValueError("폴더 설정 파일이 손상되었습니다") from error
    if isinstance(data, dict) and set(data) == {"source_root", "output_root"}:
        return validate_folder_lists([data["source_root"]], [data["output_root"]])
    if not isinstance(data, dict) or set(data) != {"source_roots", "output_roots"}:
        raise ValueError("폴더 설정 형식이 잘못되었습니다")
    return validate_folder_lists(data["source_roots"], data["output_roots"])


def save_folder_lists(source_roots: list[str], output_roots: list[str], *,
                      path: Path | None = None) -> MultiFolderConfig:
    config = validate_folder_lists(source_roots, output_roots)
    _write_config(config, path)
    return config
