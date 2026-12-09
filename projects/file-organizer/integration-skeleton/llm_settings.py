"""GUI 공통 LLM 연결 설정. 설정 저장은 서버 요청을 발생시키지 않는다."""

import json
import os
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from urllib.parse import urlsplit

import classifier
import folder_config


def config_path() -> Path:
    return folder_config.config_path().with_name("llm.json")


def defaults() -> dict[str, str]:
    return {"endpoint": os.environ.get("JAPA_LLM_ENDPOINT", classifier.DEFAULT_LLM_ENDPOINT),
            "model": os.environ.get("JAPA_LLM_MODEL", classifier.DEFAULT_LLM_MODEL)}


def validate(endpoint: str, model: str) -> dict[str, str]:
    if not isinstance(endpoint, str) or not isinstance(model, str):
        raise ValueError("서버 주소와 모델명은 문자열이어야 합니다.")
    endpoint, model = endpoint.strip(), model.strip()
    try:
        address = urlsplit(endpoint)
        if (address.scheme not in ("http", "https") or not address.hostname or address.port == 0
                or address.username is not None or address.password is not None or address.fragment
                or any(char.isspace() or ord(char) < 32 for char in endpoint) or not model):
            raise ValueError
    except ValueError:
        raise ValueError("http(s) API 주소와 모델명을 입력하세요. 주소에 계정 정보나 #은 넣지 마세요.") from None
    return {"endpoint": endpoint, "model": model}


def load() -> dict[str, str]:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return validate(**defaults())
    except (ValueError, UnicodeError) as error:
        raise ValueError("저장된 LLM 설정을 읽을 수 없습니다. 연결 설정에서 다시 저장하세요.") from error
    if not isinstance(data, dict) or set(data) != {"endpoint", "model"}:
        raise ValueError("저장된 LLM 설정 형식이 잘못되었습니다.")
    return validate(**data)


def save(endpoint: str, model: str) -> dict[str, str]:
    config = validate(endpoint, model)
    folder_config._write_config(config, config_path())
    return config


class ConnectionSettings(tk.Toplevel):
    def __init__(self, parent: tk.Misc, config: dict[str, str],
                 on_saved: Callable[[dict[str, str]], None]) -> None:
        super().__init__(parent)
        self.title("LLM 연결 설정 · default / manual 공통")
        self.geometry("740x250")
        self.transient(parent)
        self.on_saved = on_saved
        self.fields = {}
        for key, label in (("endpoint", "서버 API 주소"), ("model", "모델명")):
            row = ttk.Frame(self)
            row.pack(fill="x", padx=12, pady=6)
            ttk.Label(row, text=label, width=16).pack(side="left")
            variable = tk.StringVar(self, value=config[key])
            ttk.Entry(row, textvariable=variable).pack(fill="x", expand=True)
            self.fields[key] = variable
        ttk.Label(self, text="OpenAI 호환 chat/completions API의 전체 주소와 서버에 등록된 모델명을 입력하세요.\n"
                            "저장하면 새로 여는 자동·수동 검토 창부터 적용됩니다. 다음 실행에도 유지됩니다.",
                  wraplength=700).pack(padx=12, pady=6)
        self.status = tk.StringVar(self)
        ttk.Label(self, textvariable=self.status, wraplength=700).pack(padx=12)
        controls = ttk.Frame(self)
        controls.pack(pady=8)
        ttk.Button(controls, text="저장", command=self.save).pack(side="left", padx=5)
        ttk.Button(controls, text="취소", command=self.destroy).pack(side="left", padx=5)

    def save(self) -> None:
        try:
            config = save(**{key: field.get() for key, field in self.fields.items()})
        except (ValueError, OSError) as error:
            self.status.set(f"저장 실패: {error}")
            return
        self.on_saved(config)
        self.destroy()
