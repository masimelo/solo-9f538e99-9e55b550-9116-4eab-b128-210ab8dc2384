#!/usr/bin/env python3
"""Mirror adjustment console - HTTP server for the C++ plate solver.

Stdlib only. The page (web/index.html) is served here and all numerical work
is delegated to the C++ shared library via server/solver_client.py.

Endpoints
---------
GET  /api/health                 liveness + library version/path
POST /api/solve                  stateless solve (test-bench ABI over HTTP)
GET  /api/console/state          current console session state
POST /api/console/engage          validate + solve + commit if accepted
POST /api/console/stick          mark an engaged pad stuck at its force
POST /api/console/unstick        clear a pad's stuck flag
POST /api/console/reset          clear engagement and stuck locks
POST /api/console/defaults       restore the canonical 5-pad cross layout
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from solver_client import MirrorSolverClient, SolverLibraryError  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "web"
HOST = os.environ.get("MIRROR_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", os.environ.get("MIRROR_PORT", "8080")))
MAX_BODY = 4 * 1024 * 1024

CANONICAL_PADS = [
    {"x": 0.50, "y": 0.50},
    {"x": 0.25, "y": 0.50},
    {"x": 0.75, "y": 0.50},
    {"x": 0.50, "y": 0.25},
    {"x": 0.50, "y": 0.75},
]

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def default_config() -> Dict[str, Any]:
    return {
        "F": 100.0,
        "rms_limit": 0.035,
        "pads": [
            {"index": i, "x": p["x"], "y": p["y"], "stuck": False,
             "locked_force": None, "force": None}
            for i, p in enumerate(CANONICAL_PADS)
        ],
    }


class ConsoleSession:
    """Single-operator console state.

    The committed configuration and the last accepted engagement are only
    mutated after the C++ solver returns an accepted result; rejected or
    invalid requests leave the previous state untouched ("保留原态").
    """

    def __init__(self, solver: MirrorSolverClient) -> None:
        self.solver = solver
        self.lock = threading.Lock()
        self.config = default_config()
        self.engaged: Optional[Dict[str, Any]] = None
        self.events: List[Dict[str, Any]] = []
        self._log("info", "console initialized with canonical 5-pad cross layout")

    def _log(self, kind: str, message: str, extra: Optional[Dict[str, Any]] = None) -> None:
        ev = {"t": time.strftime("%H:%M:%S"), "kind": kind, "message": message}
        if extra:
            ev.update(extra)
        self.events.append(ev)
        if len(self.events) > 60:
            self.events = self.events[-60:]

    def state(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "config": json.loads(json.dumps(self.config)),
                "engaged": json.loads(json.dumps(self.engaged)) if self.engaged else None,
                "events": list(self.events),
                "solver_version": self.solver.version,
            }

    def _request_from_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Build the C++ request from an engage payload.

        Payload may contain q plus optional F/rms_limit/pads (geometry rows).
        Stuck/locked state is taken from the committed session rows so a client
        cannot invent locks out of band; geometry edits in the payload replace
        the committed layout only on successful commit.
        """
        q = payload.get("q")
        F = float(payload.get("F", self.config["F"]))
        limit = float(payload.get("rms_limit", self.config["rms_limit"]))
        raw_pads = payload.get("pads")
        if raw_pads is None:
            raw_pads = self.config["pads"]
        pads: List[Dict[str, Any]] = []
        for i, row in enumerate(raw_pads):
            committed = self.config["pads"][i] if i < len(self.config["pads"]) else None
            x = float(row["x"])
            y = float(row["y"])
            # Stuck flags are authoritative in the committed session; a payload
            # may still carry them (the frontend round-trips full rows).
            stuck = bool(row.get("stuck", committed["stuck"] if committed else False))
            locked = row.get("locked_force", row.get("locked"))
            if locked is None and committed is not None and committed.get("stuck"):
                locked = committed.get("locked_force")
            if locked is not None:
                locked = float(locked)
            pads.append({"x": x, "y": y, "stuck": stuck, "locked_force": locked})
        req: Dict[str, Any] = {
            "q": q,
            "F": F,
            "rms_limit": limit,
            "grid_N": int(payload.get("grid_N", 72)),
            "include_field": True,
            "pads": pads,
        }
        return req

    def engage(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            req = self._request_from_payload(payload)
            try:
                resp = self.solver.solve_json(req)
            except SolverLibraryError as exc:
                self._log("error", f"solver library failure: {exc}")
                return {"ok": False, "committed": False,
                        "error_code": "solver_library", "error": str(exc),
                        "state": self._state_locked()}

            if not resp.get("ok"):
                self._log("reject", f"参数/几何拒收: {resp.get('error_code')} {resp.get('error', '')}",
                          {"error_code": resp.get("error_code")})
                return {"ok": False, "committed": False, "solver": resp,
                        "state": self._state_locked()}

            if not resp.get("accepted"):
                self._log("reject",
                          f"q={req['q']:g} 最优均方根 {resp['rms']:.4f} 超过上限 {req['rms_limit']:g}，拒收并保留原挂接态",
                          {"rms_min": resp["rms"], "rms_limit": req["rms_limit"]})
                return {"ok": True, "committed": False, "accepted": False, "solver": resp,
                        "state": self._state_locked()}

            # Accepted -> commit new configuration and engagement.
            new_pads = []
            for i, p in enumerate(resp["pads"]):
                req_pad = req["pads"][i]
                new_pads.append({
                    "index": i,
                    "x": p["x"], "y": p["y"],
                    "stuck": bool(p["stuck"]),
                    "locked_force": p["locked_force"] if p["stuck"] else None,
                    "force": p["force"],
                })
            self.config = {"F": req["F"], "rms_limit": req["rms_limit"], "pads": new_pads}
            self.engaged = {
                "q": req["q"],
                "F": req["F"],
                "rms_limit": req["rms_limit"],
                "rms": resp["rms"],
                "forces": resp["forces"],
                "grid_N": resp["grid_N"],
                "field_n": resp["field_n"],
                "field": resp.get("field"),
                "elapsed_ms": resp.get("elapsed_ms"),
                "memory_peak_kb": resp.get("memory_peak_kb"),
                "at": time.strftime("%H:%M:%S"),
            }
            forces_txt = ", ".join(f"P{i}={f:g}" for i, f in enumerate(resp["forces"]))
            self._log("engage",
                      f"q={req['q']:g} 挂接成功：RMS={resp['rms']:.4f} ≤ {req['rms_limit']:g}；{forces_txt}",
                      {"rms": resp["rms"], "forces": resp["forces"]})
            return {"ok": True, "committed": True, "accepted": True, "solver": resp,
                    "state": self._state_locked()}

    def stick(self, index: int) -> Dict[str, Any]:
        with self.lock:
            if self.engaged is None:
                return {"ok": False, "error_code": "not_engaged",
                        "error": "尚无已挂接的配平结果，不能标记卡滞", "state": self._state_locked()}
            if index < 0 or index >= len(self.config["pads"]):
                return {"ok": False, "error_code": "bad_index", "error": "pad index out of range",
                        "state": self._state_locked()}
            pad = self.config["pads"][index]
            pad["stuck"] = True
            pad["locked_force"] = pad["force"]
            self._log("stick", f"垫 P{index} ({pad['x']:g},{pad['y']:g}) 卡滞，锁死出力 {pad['force']:.4f}")
            return {"ok": True, "state": self._state_locked()}

    def unstick(self, index: int) -> Dict[str, Any]:
        with self.lock:
            if index < 0 or index >= len(self.config["pads"]):
                return {"ok": False, "error_code": "bad_index", "error": "pad index out of range",
                        "state": self._state_locked()}
            pad = self.config["pads"][index]
            pad["stuck"] = False
            pad["locked_force"] = None
            self._log("unstick", f"垫 P{index} 解除卡滞")
            return {"ok": True, "state": self._state_locked()}

    def reset(self) -> Dict[str, Any]:
        with self.lock:
            for p in self.config["pads"]:
                p["stuck"] = False
                p["locked_force"] = None
                p["force"] = None
            self.engaged = None
            self._log("reset", "复位：清空挂接结果与全部卡滞锁死，垫位配置保留")
            return {"ok": True, "state": self._state_locked()}

    def defaults(self) -> Dict[str, Any]:
        with self.lock:
            self.config = default_config()
            self.engaged = None
            self._log("defaults", "恢复 (0.5,0.5)+四正交 0.25 五垫样例，F=100，RMS 上限 0.035")
            return {"ok": True, "state": self._state_locked()}

    def _state_locked(self) -> Dict[str, Any]:
        return {
            "config": json.loads(json.dumps(self.config)),
            "engaged": json.loads(json.dumps(self.engaged)) if self.engaged else None,
            "events": list(self.events),
            "solver_version": self.solver.version,
        }


class Handler(BaseHTTPRequestHandler):
    server_version = "MirrorConsole/1.0"
    session: ConsoleSession  # set on the server instance

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[mirror-console] {self.address_string()} {fmt % args}\n")

    # ---- helpers ----------------------------------------------------------
    def _send_json(self, obj: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_static(self, rel: str) -> None:
        if rel in ("", "/"):
            rel = "index.html"
        rel = rel.lstrip("/")
        path = (WEB_DIR / rel).resolve()
        try:
            path.relative_to(WEB_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = path.read_bytes()
        ctype = CONTENT_TYPES.get(path.suffix, "application/octet-stream")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if path.suffix in (".html", ".js", ".css"):
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _read_json(self) -> Optional[Dict[str, Any]]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > MAX_BODY:
            self._send_json({"ok": False, "error_code": "body_too_large",
                             "error": f"request body exceeds {MAX_BODY} bytes"},
                            HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json({"ok": False, "error_code": "bad_json", "error": str(exc)},
                            HTTPStatus.BAD_REQUEST)
            return None
        if not isinstance(data, dict):
            self._send_json({"ok": False, "error_code": "bad_request",
                             "error": "JSON body must be an object"}, HTTPStatus.BAD_REQUEST)
            return None
        return data

    # ---- routing ----------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            self._send_json({"ok": True, "service": "mirror-console",
                             "solver_version": self.session.solver.version,
                             "solver_lib": str(self.session.solver.lib_path),
                             "memory_budget_kb": 32768})
            return
        if path == "/api/console/state":
            self._send_json({"ok": True, "state": self.session.state()})
            return
        if path.startswith("/api/"):
            self._send_json({"ok": False, "error_code": "not_found",
                             "error": f"unknown API route {path}"}, HTTPStatus.NOT_FOUND)
            return
        self._send_static(path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        payload = self._read_json()
        if payload is None:
            return
        try:
            if path == "/api/solve":
                resp = self.session.solver.solve_json(payload)
                self._send_json(resp)
                return
            if path == "/api/console/engage":
                self._send_json(self.session.engage(payload))
                return
            if path == "/api/console/stick":
                self._send_json(self.session.stick(int(payload.get("index", -1))))
                return
            if path == "/api/console/unstick":
                self._send_json(self.session.unstick(int(payload.get("index", -1))))
                return
            if path == "/api/console/reset":
                self._send_json(self.session.reset())
                return
            if path == "/api/console/defaults":
                self._send_json(self.session.defaults())
                return
            self._send_json({"ok": False, "error_code": "not_found",
                             "error": f"unknown API route {path}"}, HTTPStatus.NOT_FOUND)
        except (ValueError, TypeError) as exc:
            self._send_json({"ok": False, "error_code": "bad_request", "error": str(exc)},
                            HTTPStatus.BAD_REQUEST)
        except SolverLibraryError as exc:
            self._send_json({"ok": False, "error_code": "solver_library", "error": str(exc)},
                            HTTPStatus.INTERNAL_SERVER_ERROR)
        except Exception as exc:  # pragma: no cover - defensive
            traceback.print_exc()
            self._send_json({"ok": False, "error_code": "internal_error", "error": str(exc)},
                            HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()


def main() -> int:
    try:
        solver = MirrorSolverClient()
    except SolverLibraryError as exc:
        print(f"[mirror-console] FATAL: {exc}", file=sys.stderr)
        return 2
    session = ConsoleSession(solver)

    server = ThreadingHTTPServer((HOST, PORT), Handler)
    Handler.session = session  # type: ignore[attr-defined]
    print(f"[mirror-console] C++ solver {solver.version} loaded from {solver.lib_path}",
          file=sys.stderr)
    print(f"[mirror-console] mirror adjustment console listening on http://{HOST}:{PORT}",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[mirror-console] shutting down", file=sys.stderr)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
