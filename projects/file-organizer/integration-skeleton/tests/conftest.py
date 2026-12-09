"""GUI 테스트 전체가 하나의 Tk 인터프리터를 공유해 반복 초기화를 피한다."""

import tkinter as tk

import pytest


@pytest.fixture(scope="session")
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"tk 초기화 불가: {error}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture(scope="class")
def gui_root(request, tk_root):
    request.cls.root = tk_root
    yield
    for widget in tk_root.winfo_children():
        widget.destroy()
