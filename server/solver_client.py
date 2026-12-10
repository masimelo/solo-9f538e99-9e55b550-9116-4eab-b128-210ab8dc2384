"""ctypes bridge to the C++ mirror solver library.

The web backend never re-implements the numerics: every solve/validation call
goes through libmirror_solver.so's stable JSON C ABI
(mirror_solve_json / mirror_free_string).
"""

from __future__ import annotations

import ctypes
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LIB_PATH = REPO_ROOT / "cpp" / "build" / "libmirror_solver.so"


class SolverLibraryError(RuntimeError):
    pass


class MirrorSolverClient:
    def __init__(self, lib_path: str | os.PathLike[str] | None = None) -> None:
        path = Path(lib_path or os.environ.get("MIRROR_LIB") or DEFAULT_LIB_PATH)
        if not path.exists():
            raise SolverLibraryError(
                f"C++ solver library not found at {path}; build it with 'make -C cpp'"
            )
        self._path = path
        self._lib = ctypes.CDLL(str(path))
        self._lib.mirror_solve_json.restype = ctypes.c_void_p
        self._lib.mirror_solve_json.argtypes = [ctypes.c_char_p]
        self._lib.mirror_free_string.restype = None
        self._lib.mirror_free_string.argtypes = [ctypes.c_void_p]
        self._lib.mirror_version.restype = ctypes.c_char_p
        self._lib.mirror_version.argtypes = []
        self.version = self._lib.mirror_version().decode("utf-8")
        self._lock = threading.Lock()

    @property
    def lib_path(self) -> Path:
        return self._path

    def solve_json(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Call mirror_solve_json with a request dict and return the response."""
        payload = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with self._lock:
            ptr = self._lib.mirror_solve_json(payload)
            if not ptr:
                raise SolverLibraryError("mirror_solve_json returned a null pointer")
            try:
                raw = ctypes.string_at(ptr).decode("utf-8")
            finally:
                self._lib.mirror_free_string(ctypes.c_void_p(ptr))
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SolverLibraryError(f"invalid JSON from solver: {exc}: {raw[:200]}") from exc
