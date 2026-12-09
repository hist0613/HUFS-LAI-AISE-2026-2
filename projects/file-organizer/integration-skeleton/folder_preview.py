"""읽기 전용 PDF·PNG 폴더 미리보기."""

import os
import stat
import subprocess
import sys
import tkinter as tk
from contextlib import closing
from pathlib import Path
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image


class ThumbnailError(Exception):
    """카드 한 개의 미리보기 생성에 실패했다."""


def preview_files(folder: Path) -> list[Path]:
    """선택한 폴더 바로 아래에 있는 PDF·PNG 후보를 파일명 순으로 찾는다."""
    candidates = []
    for path in folder.iterdir():
        if path.suffix.lower() not in {".pdf", ".png"}:
            continue
        try:
            if not stat.S_ISREG(path.stat().st_mode):
                continue
        except OSError:
            # 목록에 이름이 있으면 읽을 수 없는 이유도 카드에서 안내한다.
            pass
        candidates.append(path)
    return sorted(candidates, key=lambda path: (path.name.casefold(), path.name))


def _pdf_thumbnail(path: Path, size: tuple[int, int], resample: int) -> "Image":
    import pypdfium2 as pdfium

    try:
        with pdfium.PdfDocument(path) as document:
            if not len(document):
                raise ThumbnailError("PDF에 표시할 페이지가 없습니다.")
            with closing(document[0]) as page:
                width, height = page.get_size()
                scale = min(size[0] / width, size[1] / height)
                with closing(page.render(scale=scale)) as bitmap:
                    # Pillow 이미지가 PDFium의 버퍼를 참조할 수 있다.
                    image = bitmap.to_pil().copy()
    except (pdfium.PdfiumError, ZeroDivisionError) as error:
        raise ThumbnailError("PDF 첫 페이지를 렌더링할 수 없습니다.") from error
    image.thumbnail(size, resample)
    return image


def load_thumbnail(path: Path, size: tuple[int, int] = (160, 120)) -> "Image":
    """PDF 첫 페이지 또는 PNG를 읽어 지정한 크기 안에 들어오는 이미지를 만든다."""
    try:
        from PIL import Image
    except ImportError as error:
        raise ThumbnailError("미리보기에 필요한 Pillow를 설치해 주세요.") from error

    try:
        if path.suffix.lower() == ".pdf":
            return _pdf_thumbnail(path, size, Image.Resampling.LANCZOS)
        with Image.open(path, formats=("PNG",)) as original:
            original.thumbnail(size, Image.Resampling.LANCZOS)
            return original.copy()
    except ImportError as error:
        raise ThumbnailError("PDF 미리보기에 필요한 pypdfium2를 설치해 주세요.") from error
    except (OSError, Image.DecompressionBombError) as error:
        raise ThumbnailError("파일을 열거나 이미지를 읽을 수 없습니다.") from error


def _open_file(parent: tk.Misc, path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(str(path))
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(path)])
    except OSError as error:
        messagebox.showerror("파일 열기 실패", f"{path.name}\n{error}", parent=parent)


def show_folder_preview(parent: tk.Misc, folder: Path) -> tk.Toplevel:
    """선택한 폴더의 썸네일과 원본 파일 열기 버튼을 표시한다."""
    paths = iter(preview_files(folder))
    window = tk.Toplevel(parent)
    window.title("폴더 미리보기")
    window.geometry("600x500")
    ttk.Label(window, text=str(folder), wraplength=570).pack(anchor="w", padx=10, pady=8)

    canvas = tk.Canvas(window, highlightthickness=0)
    scroll = ttk.Scrollbar(window, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=(0, 10))
    cards = ttk.Frame(canvas)
    card_area = canvas.create_window((0, 0), window=cards, anchor="nw")
    canvas.bind("<Configure>", lambda event: canvas.itemconfigure(card_area, width=event.width))
    cards.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
    window.bind(
        "<MouseWheel>", lambda event: canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
    )
    window.bind("<Button-4>", lambda _: canvas.yview_scroll(-1, "units"))
    window.bind("<Button-5>", lambda _: canvas.yview_scroll(1, "units"))

    status = ttk.Label(cards, text="미리보기 불러오는 중…")
    status.pack(anchor="w")
    pending = None

    def add_card() -> None:
        nonlocal pending
        pending = None
        path = next(paths, None)
        if path is None:
            if len(cards.winfo_children()) == 1:
                status.configure(text="이 폴더에 PDF 또는 PNG 파일이 없습니다.")
            else:
                status.destroy()
            return

        button = ttk.Button(cards, text=path.name, command=lambda: _open_file(window, path))
        button.pack(fill="x", pady=3, before=status)
        try:
            image = load_thumbnail(path)
        except ThumbnailError as error:
            button.configure(text=f"{path.name}\n미리보기 실패 · {error}")
        else:
            from PIL import ImageTk

            button.thumbnail = ImageTk.PhotoImage(image, master=window)
            button.configure(image=button.thumbnail, compound="left")
        # 카드 사이에 Tk가 사용자 입력과 창 닫기를 처리할 수 있게 한다.
        pending = window.after(10, add_card)

    def cancel_thumbnail(event: tk.Event) -> None:
        if event.widget == window and pending is not None:
            window.after_cancel(pending)

    window.bind("<Destroy>", cancel_thumbnail)
    pending = window.after_idle(add_card)
    return window
