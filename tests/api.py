"""Direct DLL test adapter. Never duplicates simulation algorithms."""
import ctypes
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Core:
    def __init__(self, path):
        self.raw = ctypes.CDLL(str(ROOT / 'build' / 'os_core.dll'))
        signatures = {
            'os_init': ([ctypes.c_wchar_p], ctypes.c_int),
            'os_close': ([], None),
            'os_command': ([ctypes.c_char_p, ctypes.c_char_p], ctypes.c_int),
            'os_get_snapshot': ([], ctypes.c_char_p),
            'os_get_file': ([ctypes.c_char_p], ctypes.c_char_p),
            'os_last_error': ([], ctypes.c_char_p),
            'os_step': ([], ctypes.c_int),
            'os_reset': ([ctypes.c_uint32], ctypes.c_int),
            'os_auto': ([ctypes.c_int, ctypes.c_uint32], ctypes.c_int),
            'os_check': ([], ctypes.c_int),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(self.raw, name)
            fn.argtypes, fn.restype = args, result
        self._result(self.raw.os_init(str(path)))

    def _result(self, result):
        if result < 0:
            raise RuntimeError(self.raw.os_last_error().decode('utf-8', errors='replace'))
        return result

    def cmd(self, command, payload=''):
        self._result(self.raw.os_command(command.encode('utf-8'), payload.encode('utf-8')))

    def snapshot(self):
        return json.loads(self.raw.os_get_snapshot().decode('utf-8'))

    def read(self, path):
        value = self.raw.os_get_file(path.encode('utf-8'))
        if value is None:
            raise RuntimeError(self.raw.os_last_error().decode('utf-8'))
        return value.decode('utf-8')

    def step(self, n=1):
        for _ in range(n):
            self._result(self.raw.os_step())
            self.check()
        return self.snapshot()

    def check(self):
        return self._result(self.raw.os_check())

    def reset(self, seed=42):
        self._result(self.raw.os_reset(seed))

    def auto(self, enabled, seed=42):
        self._result(self.raw.os_auto(int(enabled), seed))

    def close(self):
        self.raw.os_close()
