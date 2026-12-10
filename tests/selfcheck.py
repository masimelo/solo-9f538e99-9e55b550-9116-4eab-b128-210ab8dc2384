#!/usr/bin/env python3
"""Self-check / test-bench script for the telescope mirror adjustment console.

Reproduces the acceptance scenario from the task specification:

  * canonical layout: centre (0.5,0.5) plus four orthogonal pads 0.25 away,
    pad side 0.125, F=100, RMS limit 0.035;
  * q=1000            -> centre force ~ -62.5,  RMS ~ 0.0275 (accepted);
  * stick (0.25,0.5) at its current force, q=300
                      -> centre force ~  57.4,  RMS ~ 0.0214 (accepted);
  * q=-200 (same lock)-> best RMS ~ 0.0423 > 0.035 -> rejected, state kept.

Tolerances are exactly those given in the task: force +/- 1.2, RMS +/- 8e-4.

Transports:
  --base-url URL   exercise the running Docker Compose / HTTP service
                   (also runs the stateful /api/console session checks);
  --cli PATH       call cpp/build/mirror_solver_cli directly (C++ library path);
  neither          auto-detect: HTTP if a server answers, otherwise the CLI
                   next to this repository.

Artifacts:
  --out-dir DIR    per-case request/response JSON batches (default: a private
                   mktemp-style /tmp/solo-check.XXXXXXXX directory, removed
                   after the run unless --keep-temp);
  --report PATH    JSON verdict report written into the workspace by default.

Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

FORCE_TOL = 1.2
RMS_TOL = 8e-4
MEM_BUDGET_KB = 32768

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CLI = ROOT / "cpp" / "build" / "mirror_solver_cli"
DEFAULT_REPORT = ROOT / "tests" / "selfcheck-report.json"

CANONICAL_PADS = [
    {"x": 0.50, "y": 0.50},
    {"x": 0.25, "y": 0.50},
    {"x": 0.75, "y": 0.50},
    {"x": 0.50, "y": 0.25},
    {"x": 0.50, "y": 0.75},
]


def pad_rows(stuck_index: Optional[int] = None, locked: Optional[float] = None) -> List[Dict[str, Any]]:
    rows = []
    for i, p in enumerate(CANONICAL_PADS):
        is_stuck = stuck_index is not None and i == stuck_index
        rows.append({
            "x": p["x"], "y": p["y"],
            "stuck": is_stuck,
            "locked_force": locked if is_stuck else None,
        })
    return rows


def base_request(q: float, pads: List[Dict[str, Any]], **over) -> Dict[str, Any]:
    req: Dict[str, Any] = {
        "q": q,
        "F": 100.0,
        "rms_limit": 0.035,
        # grid_N intentionally omitted: exercises the C++ library default (72).
        "include_field": False,
        "pads": pads,
    }
    req.update(over)
    return req


class Checker:
    def __init__(self, out_dir: Path, report_path: Path) -> None:
        self.out_dir = out_dir
        self.report_path = report_path
        self.results: List[Dict[str, Any]] = []
        self.case_no = 0

    def check(self, name: str, ok: bool, detail: str = "", **extra: Any) -> bool:
        rec = {"name": name, "passed": bool(ok), "detail": detail}
        rec.update(extra)
        self.results.append(rec)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
        return bool(ok)

    def save_case(self, label: str, req: Any, resp: Any) -> None:
        self.case_no += 1
        fn = self.out_dir / f"case_{self.case_no:02d}_{label}.json"
        try:
            fn.write_text(json.dumps({"request": req, "response": resp}, ensure_ascii=False, indent=2),
                          encoding="utf-8")
        except OSError:
            pass

    def write_report(self, mode: str, transport: str) -> None:
        passed = sum(1 for r in self.results if r["passed"])
        total = len(self.results)
        report = {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mode": mode,
            "transport": transport,
            "passed": passed,
            "total": total,
            "all_passed": passed == total,
            "force_tolerance": FORCE_TOL,
            "rms_tolerance": RMS_TOL,
            "results": self.results,
        }
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        self.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n报告已写入 {self.report_path} ({passed}/{total} 通过)")


class Transport:
    def solve(self, req: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def raw(self, text: str) -> Tuple[int, Any]:
        raise NotImplementedError

    def console_get(self, path: str) -> Any:
        raise NotImplementedError

    def console_post(self, path: str, body: Dict[str, Any]) -> Any:
        raise NotImplementedError

    def close(self) -> None:
        pass


class HttpTransport(Transport):
    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")

    def _request(self, method: str, path: str, body: Optional[bytes] = None,
                 ctype: str = "application/json") -> Tuple[int, Any]:
        url = self.base + path
        headers = {}
        data = None
        if body is not None:
            data = body
            headers["Content-Type"] = ctype
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
        try:
            return status, json.loads(raw)
        except json.JSONDecodeError:
            return status, {"_raw": raw[:500]}

    def solve(self, req: Dict[str, Any]) -> Dict[str, Any]:
        _, data = self._request("POST", "/api/solve",
                                json.dumps(req, ensure_ascii=False).encode("utf-8"))
        return data

    def raw(self, text: str) -> Tuple[int, Any]:
        return self._request("POST", "/api/solve", text.encode("utf-8"),
                             ctype="application/json")

    def console_get(self, path: str) -> Any:
        _, data = self._request("GET", path)
        return data

    def get_text(self, path: str) -> Tuple[int, str]:
        url = self.base + path
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", errors="replace")

    def console_post(self, path: str, body: Dict[str, Any]) -> Any:
        _, data = self._request("POST", path, json.dumps(body).encode("utf-8"))
        return data


class CliTransport(Transport):
    def __init__(self, cli_path: Path) -> None:
        self.cli = str(cli_path)

    def _run(self, text: str) -> Dict[str, Any]:
        p = subprocess.run([self.cli, "-"], input=text, capture_output=True, text=True, timeout=180)
        if p.returncode != 0:
            raise RuntimeError(f"CLI exited {p.returncode}: {p.stderr.strip()}")
        return json.loads(p.stdout)

    def solve(self, req: Dict[str, Any]) -> Dict[str, Any]:
        return self._run(json.dumps(req, ensure_ascii=False))

    def raw(self, text: str) -> Tuple[int, Any]:
        try:
            return 0, self._run(text)
        except Exception as exc:  # CLI returns JSON even for domain errors
            return 2, {"ok": False, "error_code": "cli_error", "error": str(exc)}

    def console_get(self, path: str) -> Any:
        raise RuntimeError("stateful console checks require --base-url HTTP mode")

    def console_post(self, path: str, body: Dict[str, Any]) -> Any:
        raise RuntimeError("stateful console checks require --base-url HTTP mode")


def http_available(base_url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/api/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def run_numeric_scenario(c: Checker, t: Transport) -> Dict[str, Any]:
    """The three anchor cases; returns the key responses."""
    # ---- Case A: q=1000, all five pads free ----
    req_a = base_request(1000.0, pad_rows())
    resp_a = t.solve(req_a)
    c.save_case("A_q1000_free", req_a, resp_a)
    a_ok = resp_a.get("ok") is True
    c.check("A 请求被接受并完成求解", a_ok, str(resp_a.get("error", resp_a.get("error_code", ""))))
    if a_ok:
        c.check("A 挂接标志 accepted=true（RMS≤0.035）", resp_a.get("accepted") is True,
                f"rms={resp_a.get('rms'):.6f}" if isinstance(resp_a.get("rms"), (int, float)) else "")
        fc = resp_a["forces"][0]
        rms = resp_a["rms"]
        c.check(f"A 中垫出力 ≈ -62.5（容差 {FORCE_TOL}）", abs(fc - (-62.5)) <= FORCE_TOL,
                f"got {fc:.4f} (期望 -62.5)")
        c.check(f"A 全镜 RMS ≈ 0.0275（容差 {RMS_TOL}）", abs(rms - 0.0275) <= RMS_TOL,
                f"got {rms:.6f} (期望 0.0275)")
        c.check("A 返回 5 块垫出力", len(resp_a.get("forces", [])) == 5,
                f"forces={[round(x, 3) for x in resp_a.get('forces', [])]}")
        rss = resp_a.get("memory_peak_kb")
        c.check(f"A 求解库峰值内存 < {MEM_BUDGET_KB} KB (32 MiB)",
                isinstance(rss, (int, float)) and 0 < rss < MEM_BUDGET_KB, f"VmHWM={rss} KB")
        c.check("A 外层四垫为对称最优（含 -F 饱和）",
                all(abs(resp_a["forces"][i] - resp_a["forces"][1]) < 1e-6 for i in (2, 3, 4)),
                f"outer={[round(resp_a['forces'][i], 3) for i in (1,2,3,4)]}")
    else:
        fc = rms = None

    # ---- Case B: stick P1 (0.25,0.5) at its A output, q=300 ----
    locked_f1 = resp_a["pads"][1]["force"] if a_ok else -100.0
    req_b = base_request(300.0, pad_rows(stuck_index=1, locked=locked_f1))
    resp_b = t.solve(req_b)
    c.save_case("B_q300_stickP1", req_b, resp_b)
    b_ok = resp_b.get("ok") is True
    c.check("B 卡滞后请求完成求解", b_ok, str(resp_b.get("error", resp_b.get("error_code", ""))))
    if b_ok:
        c.check("B 挂接标志 accepted=true", resp_b.get("accepted") is True,
                f"rms={resp_b.get('rms'):.6f}")
        fc_b = resp_b["forces"][0]
        rms_b = resp_b["rms"]
        c.check(f"B 中垫出力 ≈ 57.4（容差 {FORCE_TOL}）", abs(fc_b - 57.4) <= FORCE_TOL,
                f"got {fc_b:.4f} (期望 57.4)")
        c.check(f"B 全镜 RMS ≈ 0.0214（容差 {RMS_TOL}）", abs(rms_b - 0.0214) <= RMS_TOL,
                f"got {rms_b:.6f} (期望 0.0214)")
        c.check("B 卡滞垫 P1 出力锁死为 A 时刻值",
                abs(resp_b["forces"][1] - locked_f1) < 1e-9,
                f"locked={locked_f1:.4f} returned={resp_b['forces'][1]:.4f}")
        c.check("B 中垫转为正向出力（卡滞过补偿后的再配平）", resp_b["forces"][0] > 0,
                f"center={resp_b['forces'][0]:.3f}")

    # ---- Case C: same lock, q=-200 -> over limit rejection ----
    req_c = base_request(-200.0, pad_rows(stuck_index=1, locked=locked_f1))
    resp_c = t.solve(req_c)
    c.save_case("C_q-200_overlimit", req_c, resp_c)
    c_ok = resp_c.get("ok") is True
    c.check("C 求解正常返回（领域性超限而非崩溃）", c_ok,
            str(resp_c.get("error", resp_c.get("error_code", ""))))
    if c_ok:
        rms_c = resp_c["rms"]
        c.check(f"C 最优 RMS ≈ 0.0423（容差 {RMS_TOL}）", abs(rms_c - 0.0423) <= RMS_TOL,
                f"got {rms_c:.6f} (期望 0.0423)")
        c.check("C 最小可达 RMS 仍超过上限 0.035 -> accepted=false（拒收）",
                resp_c.get("accepted") is False and rms_c > 0.035, f"rms={rms_c:.6f}")
    return {"A": resp_a, "B": resp_b, "C": resp_c, "locked_f1": locked_f1}


def run_validation(c: Checker, t: Transport) -> None:
    # Non-positive limits
    for label, over, code in [
        ("F=0", {"F": 0.0}, "invalid_limit"),
        ("F=-10", {"F": -10.0}, "invalid_limit"),
        ("rms_limit=0", {"rms_limit": 0.0}, "invalid_limit"),
    ]:
        req = base_request(1000.0, pad_rows(), **over)
        resp = t.solve(req)
        c.save_case("valid_" + label.replace("=", "_").replace(" ", ""), req, resp)
        c.check(f"限值非正拒收（{label} -> {code}）",
                resp.get("ok") is False and resp.get("error_code") == code,
                f"code={resp.get('error_code')} msg={resp.get('error', '')}")

    # Out of bounds
    bad_oob = pad_rows()
    bad_oob[0] = {"x": 0.05, "y": 0.5, "stuck": False, "locked_force": None}
    req = base_request(1000.0, bad_oob)
    resp = t.solve(req)
    c.save_case("valid_out_of_bounds", req, resp)
    c.check("垫越界拒收（中心 x=0.05）",
            resp.get("ok") is False and resp.get("error_code") == "pad_out_of_bounds",
            f"code={resp.get('error_code')}")

    bad_oob2 = pad_rows()
    bad_oob2[0] = {"x": 0.97, "y": 0.5, "stuck": False, "locked_force": None}
    resp = t.solve(base_request(1000.0, bad_oob2))
    c.check("垫越界拒收（中心 x=0.97）",
            resp.get("ok") is False and resp.get("error_code") == "pad_out_of_bounds",
            f"code={resp.get('error_code')}")

    # Overlap
    overlap = [
        {"x": 0.50, "y": 0.50, "stuck": False, "locked_force": None},
        {"x": 0.55, "y": 0.50, "stuck": False, "locked_force": None},
    ]
    resp = t.solve(base_request(1000.0, overlap))
    c.save_case("valid_overlap", base_request(1000.0, overlap), resp)
    c.check("垫重叠拒收（(0.5,0.5) 与 (0.55,0.5)）",
            resp.get("ok") is False and resp.get("error_code") == "pad_overlap",
            f"code={resp.get('error_code')} msg={resp.get('error', '')}")

    # Edge touching is allowed
    touching = [
        {"x": 0.4375, "y": 0.5, "stuck": False, "locked_force": None},
        {"x": 0.5625, "y": 0.5, "stuck": False, "locked_force": None},
    ]
    resp = t.solve(base_request(1000.0, touching))
    c.check("边相切（间距恰为 0.125）视为不重叠并可求解",
            resp.get("ok") is True and resp.get("accepted") in (True, False),
            f"code={resp.get('error_code')} rms={resp.get('rms')}")

    # Pad count bounds
    resp = t.solve(base_request(1000.0, []))
    c.check("0 块垫拒收", resp.get("ok") is False and resp.get("error_code") == "invalid_pad_count",
            f"code={resp.get('error_code')}")
    ten = [{"x": 0.1 + 0.08 * i, "y": 0.1 + 0.08 * (i % 2), "stuck": False, "locked_force": None}
           for i in range(10)]
    resp = t.solve(base_request(1000.0, ten))
    c.check("10 块垫拒收（上限 9）",
            resp.get("ok") is False and resp.get("error_code") == "invalid_pad_count",
            f"code={resp.get('error_code')}")

    # Malformed JSON transport-level check
    status, data = t.raw("{not json")
    c.check("非法 JSON 返回 bad_json",
            (isinstance(data, dict) and data.get("error_code") == "bad_json") or status == 400,
            f"status={status} data={str(data)[:120]}")


def run_console_flow(c: Checker, t: HttpTransport) -> None:
    """Stateful session: engage A -> stick P1 -> engage B -> reject C keeps B."""
    health = t.console_get("/api/health")
    c.check("HTTP /api/health 在线且报告 C++ 库版本",
            health.get("ok") is True and bool(health.get("solver_version")),
            f"version={health.get('solver_version')} lib={Path(health.get('solver_lib', '')).name}")

    page_status, page = t.get_text("/")
    c.check("首页 HTML 可访问且包含调镜台",
            page_status == 200 and "调镜台" in page and "/app.js" in page,
            f"status={page_status}")
    js_status, js = t.get_text("/app.js")
    c.check("前端 /app.js 可访问", js_status == 200 and "doEngage" in js,
            f"status={js_status}")
    css_status, css = t.get_text("/styles.css")
    c.check("前端 /styles.css 可访问", css_status == 200 and "rms" in css.lower(),
            f"status={css_status}")

    st0 = t.console_get("/api/console/state")
    c.check("控制台初始为五垫十字默认配置",
            st0.get("ok") and len(st0["state"]["config"]["pads"]) == 5
            and abs(st0["state"]["config"]["F"] - 100) < 1e-9
            and abs(st0["state"]["config"]["rms_limit"] - 0.035) < 1e-12,
            "")

    # Reset first to a known session.
    t.console_post("/api/console/reset", {})
    t.console_post("/api/console/defaults", {})

    # Engage A through the stateful endpoint (full canonical payload).
    eng_a = t.console_post("/api/console/engage", {
        "q": 1000.0, "F": 100.0, "rms_limit": 0.035,
        "pads": pad_rows(),
    })
    c.save_case("console_A", {"q": 1000}, eng_a)
    c.check("控制台 A：committed=true 且 accepted=true",
            eng_a.get("committed") is True and eng_a.get("accepted") is True,
            f"committed={eng_a.get('committed')} resp_ok={eng_a.get('ok')}")
    if eng_a.get("committed"):
        f0 = eng_a["solver"]["forces"][0]
        rms = eng_a["solver"]["rms"]
        c.check(f"控制台 A 中垫 ≈ -62.5（±{FORCE_TOL}）", abs(f0 + 62.5) <= FORCE_TOL, f"got {f0:.4f}")
        c.check(f"控制台 A RMS ≈ 0.0275（±{RMS_TOL}）", abs(rms - 0.0275) <= RMS_TOL, f"got {rms:.6f}")
        locked = eng_a["solver"]["forces"][1]

        stick = t.console_post("/api/console/stick", {"index": 1})
        c.check("控制台标记 P1 卡滞成功", stick.get("ok") is True
                and stick["state"]["config"]["pads"][1]["stuck"] is True
                and abs(stick["state"]["config"]["pads"][1]["locked_force"] - locked) < 1e-9,
                f"locked={stick.get('state', {}).get('config', {}).get('pads', [{}, {}])[1].get('locked_force')}")

        eng_b = t.console_post("/api/console/engage", {"q": 300.0})  # pads from session
        c.save_case("console_B", {"q": 300}, eng_b)
        c.check("控制台 B：卡滞后 q=300 挂接成功",
                eng_b.get("committed") is True and eng_b.get("accepted") is True,
                f"committed={eng_b.get('committed')}")
        if eng_b.get("committed"):
            c.check(f"控制台 B 中垫 ≈ 57.4（±{FORCE_TOL}）",
                    abs(eng_b["solver"]["forces"][0] - 57.4) <= FORCE_TOL,
                    f"got {eng_b['solver']['forces'][0]:.4f}")
            c.check(f"控制台 B RMS ≈ 0.0214（±{RMS_TOL}）",
                    abs(eng_b["solver"]["rms"] - 0.0214) <= RMS_TOL,
                    f"got {eng_b['solver']['rms']:.6f}")
            b_center = eng_b["solver"]["forces"][0]
            b_rms = eng_b["solver"]["rms"]

            eng_c = t.console_post("/api/console/engage", {"q": -200.0})
            c.save_case("console_C", {"q": -200}, eng_c)
            c.check("控制台 C：q=-200 超限被拒收（committed=false, accepted=false）",
                    eng_c.get("committed") is False and eng_c.get("accepted") is False
                    and abs(eng_c["solver"]["rms"] - 0.0423) <= RMS_TOL,
                    f"rms={eng_c.get('solver', {}).get('rms')}")

            st_after_c = t.console_get("/api/console/state")["state"]
            eng = st_after_c.get("engaged")
            c.check("拒收后保留原态：仍为 q=300 的 B 挂接结果",
                    eng is not None and abs(eng["q"] - 300.0) < 1e-9
                    and abs(eng["forces"][0] - b_center) < 1e-9
                    and abs(eng["rms"] - b_rms) < 1e-12,
                    f"engaged.q={eng and eng.get('q')} center={eng and eng.get('forces', [None])[0]}")
            c.check("拒收后卡滞标记仍保留",
                    st_after_c["config"]["pads"][1]["stuck"] is True)

            # Invalid engage must also preserve the committed B state.
            bad = t.console_post("/api/console/engage",
                                 {"q": 100.0, "F": 0.0, "rms_limit": 0.035, "pads": pad_rows()})
            st_bad = t.console_get("/api/console/state")["state"]
            c.check("非法限值请求不改变已提交状态",
                    bad.get("ok") is False and st_bad["engaged"] is not None
                    and abs(st_bad["engaged"]["q"] - 300.0) < 1e-9,
                    f"code={bad.get('error_code', bad.get('solver', {}).get('error_code'))}")

        rst = t.console_post("/api/console/reset", {})
        c.check("复位清空：engaged=null 且全部卡滞解除",
                rst.get("ok") and rst["state"]["engaged"] is None
                and all(not p["stuck"] for p in rst["state"]["config"]["pads"]), "")
        dft = t.console_post("/api/console/defaults", {})
        c.check("恢复默认样例成功（5 垫）",
                dft.get("ok") and len(dft["state"]["config"]["pads"]) == 5, "")


def main() -> int:
    ap = argparse.ArgumentParser(description="Mirror console acceptance self-check")
    ap.add_argument("--base-url", default=os.environ.get("MIRROR_URL", "http://127.0.0.1:8080"),
                    help="HTTP console base URL (enables stateful checks)")
    ap.add_argument("--cli", default=str(DEFAULT_CLI),
                    help="Path to mirror_solver_cli for direct C++ library checks")
    ap.add_argument("--mode", choices=["auto", "http", "cli"], default="auto")
    ap.add_argument("--out-dir", default=None,
                    help="Directory for per-case JSON batches (default: private mktemp dir)")
    ap.add_argument("--report", default=str(DEFAULT_REPORT),
                    help="Path for the JSON verdict report")
    ap.add_argument("--keep-temp", action="store_true", help="Keep the temporary out-dir")
    args = ap.parse_args()

    auto_out = args.out_dir is None
    if args.out_dir:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
    else:
        out_dir = Path(tempfile.mkdtemp(prefix="solo-check."))
    report_path = Path(args.report) if args.report else DEFAULT_REPORT

    print(f"输出目录: {out_dir}" + ("（临时，结束清理）" if auto_out and not args.keep_temp else ""))
    print(f"报告路径: {report_path}")

    mode = args.mode
    transport: Transport
    if mode == "http":
        transport = HttpTransport(args.base_url)
        used = f"HTTP {args.base_url}"
    elif mode == "cli":
        cli_path = Path(args.cli)
        if not cli_path.exists():
            print(f"ERROR: CLI not found at {cli_path}; build with 'make -C cpp' first", file=sys.stderr)
            return 2
        transport = CliTransport(cli_path)
        used = f"CLI {cli_path}"
    else:
        if http_available(args.base_url):
            transport = HttpTransport(args.base_url)
            used = f"HTTP {args.base_url} (auto-detected)"
            mode = "http"
        else:
            cli_path = Path(args.cli)
            if not cli_path.exists():
                print(f"ERROR: no HTTP server at {args.base_url} and CLI missing at {cli_path}",
                      file=sys.stderr)
                return 2
            transport = CliTransport(cli_path)
            used = f"CLI {cli_path} (HTTP unavailable, auto-detected)"
            mode = "cli"

    print(f"传输方式: {used}\n")
    checker = Checker(out_dir, report_path)
    started = time.time()
    try:
        run_numeric_scenario(checker, transport)
        run_validation(checker, transport)
        if isinstance(transport, HttpTransport):
            run_console_flow(checker, transport)
    finally:
        checker.write_report(mode, used)
        transport.close()
        if auto_out and not args.keep_temp:
            shutil.rmtree(out_dir, ignore_errors=True)

    all_passed = all(r["passed"] for r in checker.results)
    print(f"\n总计 {sum(1 for r in checker.results if r['passed'])}/{len(checker.results)} 项通过 "
          f"({time.time() - started:.1f}s)")
    if not all_passed:
        print("存在失败项，详见报告。", file=sys.stderr)
        return 1
    print("SELF-CHECK PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
