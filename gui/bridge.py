"""Typed, synchronous ctypes boundary to the simulated operating system."""
from __future__ import annotations

import ctypes
import json
import sys
from pathlib import Path
from typing import Optional


class CoreError(RuntimeError):
    """A user-visible error reported by the C kernel."""


def application_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def find_library() -> Path:
    base = application_root()
    candidates = [base / "os_core.dll", base / "build" / "os_core.dll"]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "os_core.dll")
    for path in candidates:
        if path.is_file():
            return path
    raise CoreError("找不到模拟内核 os_core.dll。请先运行 build.ps1 构建项目。")


class Kernel:
    """Own one C core session. Use only from the Tk main thread.

    ctypes.c_char_p copies returned C bytes before the next API call; JSON and
    text are decoded immediately. Python never holds pointers to core state.
    """

    def __init__(self, disk: Optional[Path] = None, library: Optional[Path] = None):
        self.disk = Path(disk or application_root() / "data" / "disk").resolve()
        self.disk.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.dll = ctypes.CDLL(str(library or find_library()))
        except OSError as exc:
            raise CoreError("无法加载 C 内核。请确认 Python 与 DLL 均为 64 位。\n" + str(exc)) from exc
        signatures = {
            "os_init": ([ctypes.c_wchar_p], ctypes.c_int),
            "os_close": ([], None),
            "os_command": ([ctypes.c_char_p, ctypes.c_char_p], ctypes.c_int),
            "os_step": ([], ctypes.c_int),
            "os_reset": ([ctypes.c_uint32], ctypes.c_int),
            "os_auto": ([ctypes.c_int, ctypes.c_uint32], ctypes.c_int),
            "os_get_snapshot": ([], ctypes.c_char_p),
            "os_get_file": ([ctypes.c_char_p], ctypes.c_char_p),
            "os_last_error": ([], ctypes.c_char_p),
            "os_check": ([], ctypes.c_int),
        }
        for name, (arguments, result) in signatures.items():
            fn = getattr(self.dll, name)
            fn.argtypes = arguments
            fn.restype = result
        self.closed = False
        self._check(self.dll.os_init(str(self.disk)))

    def _check(self, result: int) -> None:
        if result < 0:
            raw = self.dll.os_last_error()
            raise CoreError(raw.decode("utf-8", errors="replace") if raw else "内核操作失败。")

    @staticmethod
    def _encode(value: str) -> bytes:
        if "\x00" in value:
            raise CoreError("输入不能包含空字符。")
        return value.encode("utf-8")

    def command(self, command: str, payload: str = "") -> None:
        self._check(self.dll.os_command(self._encode(command), self._encode(payload)))

    def step(self) -> None:
        self._check(self.dll.os_step())

    def reset(self, seed: int = 42) -> None:
        self._check(self.dll.os_reset(seed))

    def automatic(self, enabled: bool, seed: int) -> None:
        self._check(self.dll.os_auto(int(enabled), seed))

    def check(self) -> None:
        self._check(self.dll.os_check())

    def snapshot(self) -> dict:
        raw = self.dll.os_get_snapshot()
        if not raw:
            raise CoreError("内核未返回状态。")
        return json.loads(raw.decode("utf-8"))

    def read(self, path: str) -> str:
        raw = self.dll.os_get_file(self._encode(path))
        if raw is None:
            self._check(-1)
        return raw.decode("utf-8", errors="replace")

    def close(self) -> None:
        if not self.closed:
            self.dll.os_close()
            self.closed = True
