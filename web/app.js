/* Mirror adjustment console front end (vanilla JS, no build step). */
"use strict";

const PAD_SIDE = 0.125;
const FORCE_TOL = 1.2;      // displayed/graded tolerance (used only for hints)
const RMS_TOL = 8e-4;

const ERROR_TEXT = {
  bad_json: "请求 JSON 解析失败。",
  invalid_pad_count: "垫数量非法：必须为 1～9 块方垫。",
  invalid_pad: "垫配置格式非法。",
  invalid_limit: "限值非正：正力限 F 与均方根上限都必须是大于 0 的数。",
  invalid_q: "仰角载荷 q 必须是有限数值（可为负）。",
  invalid_grid: "求解网格参数非法。",
  pad_out_of_bounds: "垫越界：边长 0.125 的方垫必须完全位于 [0,1]² 镜内，中心坐标须在 [0.0625, 0.9375]。",
  pad_overlap: "垫重叠：任意两块方垫在 x、y 两个方向的中心间距都不得小于 0.125（边相切允许）。",
  invalid_locked_force: "卡滞垫的锁死出力必须在 [-F, F] 内。",
  not_engaged: "还没有成功挂接的配平结果，请先求解并挂接。",
  bad_index: "垫序号不存在。",
  solver_library: "C++ 求解库调用失败。",
  internal_error: "求解器内部错误。",
  body_too_large: "请求体过大。",
};

const els = {
  q: document.getElementById("qInput"),
  F: document.getElementById("FInput"),
  limit: document.getElementById("limitInput"),
  padRows: document.getElementById("padRows"),
  engageBtn: document.getElementById("engageBtn"),
  sampleBtn: document.getElementById("sampleBtn"),
  resetBtn: document.getElementById("resetBtn"),
  addPadBtn: document.getElementById("addPadBtn"),
  banner: document.getElementById("banner"),
  healthDot: document.getElementById("healthDot"),
  healthText: document.getElementById("healthText"),
  statusBadge: document.getElementById("statusBadge"),
  rmsValue: document.getElementById("rmsValue"),
  rmsLimitShow: document.getElementById("rmsLimitShow"),
  rmsBarFill: document.getElementById("rmsBarFill"),
  rmsBarMark: document.getElementById("rmsBarMark"),
  resultMeta: document.getElementById("resultMeta"),
  forceRows: document.getElementById("forceRows"),
  canvas: document.getElementById("fieldCanvas"),
  canvasEmpty: document.getElementById("canvasEmpty"),
  eventLog: document.getElementById("eventLog"),
  candidateBox: document.getElementById("candidateBox"),
  candidateRms: document.getElementById("candidateRms"),
  candidateLimit: document.getElementById("candidateLimit"),
  candidateForces: document.getElementById("candidateForces"),
};

let session = null;   // server console state
let rows = [];         // local editable pad rows
let dirty = false;     // local form differs from committed configuration
let busy = false;

// ---------------- API helpers ----------------
async function api(path, body) {
  const opts = body === undefined
    ? { method: "GET" }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const resp = await fetch(path, opts);
  let data = null;
  try { data = await resp.json(); } catch (_) { /* non-json */ }
  if (!resp.ok && data === null) {
    throw new Error(`HTTP ${resp.status}`);
  }
  return data;
}

function showBanner(kind, text) {
  els.banner.className = `banner ${kind}`;
  els.banner.textContent = text;
}
function clearBanner() {
  els.banner.className = "banner hidden";
  els.banner.textContent = "";
}

function showCandidate(solver, limit) {
  els.candidateBox.classList.remove("hidden");
  els.candidateRms.textContent = Number(solver.rms).toFixed(4);
  els.candidateLimit.textContent = fmtNum(limit, 4);
  const pads = (session && session.config && session.config.pads) || rows;
  els.candidateForces.innerHTML = (solver.forces || []).map((f, i) => {
    const p = pads[i] || {};
    return `<span>P${i + 1}(${fmtNum(p.x, 2)},${fmtNum(p.y, 2)}) = ${fmtNum(f, 2)}${p.stuck ? " [锁]" : ""}</span>`;
  }).join("");
}
function hideCandidate() {
  els.candidateBox.classList.add("hidden");
  els.candidateForces.innerHTML = "";
}

function errorText(code, fallback) {
  return ERROR_TEXT[code] || fallback || "请求被拒收。";
}

// ---------------- state sync ----------------
function syncRowsFromState() {
  const cfgPads = (session && session.config && session.config.pads) || [];
  rows = cfgPads.map((p) => ({
    index: p.index ?? null,
    x: p.x, y: p.y,
    stuck: !!p.stuck,
    locked_force: p.locked_force ?? null,
    force: p.force ?? null,
  }));
  if (session && session.config) {
    els.F.value = session.config.F;
    els.limit.value = session.config.rms_limit;
  }
  dirty = false;
}

async function refreshState() {
  const data = await api("/api/console/state");
  session = data.state;
  syncRowsFromState();
  renderAll();
}

// ---------------- pad table ----------------
function fmtNum(v, digits = 3) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const a = Math.abs(v);
  if (a !== 0 && (a < 1e-4 || a >= 1e6)) return v.toExponential(2);
  return Number(v.toFixed(digits)).toString();
}

function isCenterRow(r) {
  return Math.abs(r.x - 0.5) < 1e-9 && Math.abs(r.y - 0.5) < 1e-9;
}

function renderPadRows() {
  els.padRows.innerHTML = "";
  rows.forEach((r, i) => {
    const tr = document.createElement("tr");

    const tdId = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = "pad-id" + (isCenterRow(r) ? " center" : "");
    badge.textContent = isCenterRow(r) ? "中" : `P${i + 1}`;
    badge.title = `垫 ${i + 1}（服务端序号 ${r.index ?? "未提交"}）`;
    tdId.appendChild(badge);
    tr.appendChild(tdId);

    const tdX = document.createElement("td");
    const ix = document.createElement("input");
    ix.type = "number"; ix.step = "any"; ix.value = r.x; ix.dataset.field = "x";
    ix.setAttribute("aria-label", `垫${i + 1} 中心 x`);
    ix.addEventListener("input", () => { r.x = parseFloat(ix.value); dirty = true; });
    tdX.appendChild(ix);
    tr.appendChild(tdX);

    const tdY = document.createElement("td");
    const iy = document.createElement("input");
    iy.type = "number"; iy.step = "any"; iy.value = r.y; iy.dataset.field = "y";
    iy.setAttribute("aria-label", `垫${i + 1} 中心 y`);
    iy.addEventListener("input", () => { r.y = parseFloat(iy.value); dirty = true; });
    tdY.appendChild(iy);
    tr.appendChild(tdY);

    const tdStatus = document.createElement("td");
    if (r.stuck) {
      const tag = document.createElement("span");
      tag.className = "tag stuck";
      tag.textContent = `卡滞 · 锁死 ${fmtNum(r.locked_force, 2)}`;
      tdStatus.appendChild(tag);
    } else if (r.force !== null && r.force !== undefined) {
      const tag = document.createElement("span");
      tag.className = "tag free locked-force";
      tag.textContent = `当前 ${fmtNum(r.force, 2)}`;
      tdStatus.appendChild(tag);
    } else {
      const tag = document.createElement("span");
      tag.className = "tag free";
      tag.textContent = "未挂接";
      tdStatus.appendChild(tag);
    }
    tr.appendChild(tdStatus);

    const tdAct = document.createElement("td");
    const actWrap = document.createElement("div");
    actWrap.style.display = "flex";
    actWrap.style.gap = "6px";

    const canStick = session && session.engaged && !dirty && r.index !== null;
    if (r.stuck) {
      const btnUn = document.createElement("button");
      btnUn.className = "btn tiny";
      btnUn.textContent = "解除卡滞";
      btnUn.addEventListener("click", () => doUnstick(r.index));
      actWrap.appendChild(btnUn);
    } else {
      const btnSt = document.createElement("button");
      btnSt.className = "btn tiny stick";
      btnSt.textContent = "标卡滞";
      btnSt.disabled = !canStick;
      btnSt.title = canStick ? "锁死该垫当前挂接出力" : "需先求解挂接且配置未修改";
      btnSt.addEventListener("click", () => doStick(r.index));
      actWrap.appendChild(btnSt);
    }

    const btnDel = document.createElement("button");
    btnDel.className = "btn tiny del";
    btnDel.textContent = "删除";
    btnDel.disabled = rows.length <= 1;
    btnDel.addEventListener("click", () => {
      rows.splice(i, 1);
      dirty = true;
      renderPadRows();
    });
    actWrap.appendChild(btnDel);
    tdAct.appendChild(actWrap);
    tr.appendChild(tdAct);

    els.padRows.appendChild(tr);
  });
  els.addPadBtn.disabled = rows.length >= 9;
}

// ---------------- result rendering ----------------
function renderResults() {
  const eng = session ? session.engaged : null;
  const limit = parseFloat(els.limit.value) || (session && session.config.rms_limit) || 0.035;
  els.rmsLimitShow.textContent = fmtNum(limit, 4);

  if (!eng) {
    els.statusBadge.className = "badge idle";
    els.statusBadge.textContent = "待核算";
    els.rmsValue.textContent = "—";
    els.rmsBarFill.style.width = "0%";
    els.rmsBarFill.classList.remove("over");
    els.rmsBarMark.style.left = "100%";
    els.resultMeta.textContent = "提交 q 后显示最优未卡滞垫出力与全镜均方根。";
    els.forceRows.innerHTML = '<tr><td colspan="5" class="muted">尚无挂接结果</td></tr>';
    els.canvasEmpty.classList.remove("hidden");
    els.canvas.getContext("2d").clearRect(0, 0, els.canvas.width, els.canvas.height);
    return;
  }

  const rms = eng.rms;
  const accepted = rms <= eng.rms_limit + 1e-12;
  els.statusBadge.className = "badge " + (accepted ? "ok" : "reject");
  els.statusBadge.textContent = accepted ? `已挂接 · q=${fmtNum(eng.q, 2)}` : "超限 · 未挂接";
  els.rmsValue.textContent = rms.toFixed(4);

  const scaleMax = Math.max(eng.rms_limit, rms, 1e-12) * 1.12;
  const fillPct = Math.min(100, (rms / scaleMax) * 100);
  const markPct = (eng.rms_limit / scaleMax) * 100;
  els.rmsBarFill.style.width = fillPct + "%";
  els.rmsBarFill.classList.toggle("over", !accepted);
  els.rmsBarMark.style.left = markPct + "%";

  els.resultMeta.innerHTML =
    `q = <b>${fmtNum(eng.q, 3)}</b> · F = ${fmtNum(eng.F, 2)} · 网格 N=${eng.grid_N}` +
    `（${eng.field_n}×${eng.field_n} 内点）· 求解 ${fmtNum(eng.elapsed_ms, 1)} ms · 库峰值 RSS ${eng.memory_peak_kb} KB（预算 32768 KB）`;

  const cfgPads = session.config.pads;
  const F = eng.F;
  els.forceRows.innerHTML = "";
  eng.forces.forEach((f, i) => {
    const p = cfgPads[i] || {};
    const tr = document.createElement("tr");

    const tdPad = document.createElement("td");
    const idb = document.createElement("span");
    idb.className = "pad-id" + (Math.abs((p.x ?? 0.5) - 0.5) < 1e-9 && Math.abs((p.y ?? 0.5) - 0.5) < 1e-9 ? " center" : "");
    idb.textContent = `P${i + 1}`;
    tdPad.appendChild(idb);
    tr.appendChild(tdPad);

    const tdC = document.createElement("td");
    tdC.className = "muted";
    tdC.style.textAlign = "left";
    tdC.textContent = `(${fmtNum(p.x, 3)}, ${fmtNum(p.y, 3)})`;
    tr.appendChild(tdC);

    const tdF = document.createElement("td");
    const fv = document.createElement("span");
    fv.className = "force-val " + (f < 0 ? "neg" : f > 0 ? "pos" : "");
    fv.textContent = fmtNum(f, 2);
    tdF.appendChild(fv);
    tr.appendChild(tdF);

    const tdBar = document.createElement("td");
    const track = document.createElement("div");
    track.className = "force-track";
    const zero = document.createElement("div");
    zero.className = "force-zero";
    track.appendChild(zero);
    const pill = document.createElement("div");
    pill.className = "force-pill " + (f < 0 ? "neg" : "pos");
    const frac = Math.min(1, Math.abs(f) / F) * 50; // half track = F
    if (f < 0) { pill.style.right = "50%"; pill.style.width = frac + "%"; }
    else { pill.style.left = "50%"; pill.style.width = frac + "%"; }
    track.appendChild(pill);
    tdBar.appendChild(track);
    tr.appendChild(tdBar);

    const tdSt = document.createElement("td");
    if (p.stuck) {
      const tag = document.createElement("span");
      tag.className = "tag stuck";
      tag.textContent = "卡滞锁死";
      tdSt.appendChild(tag);
    } else {
      const tag = document.createElement("span");
      tag.className = "tag free";
      tag.textContent = "可调";
      tdSt.appendChild(tag);
    }
    tr.appendChild(tdSt);
    els.forceRows.appendChild(tr);
  });

  drawField(eng.field, eng.field_n, cfgPads);
}

// ---------------- canvas heatmap ----------------
function colorFor(t) {
  // t in [-1,1]: blue (negative) -> white (0) -> red (positive)
  let r, g, b;
  if (t >= 0) {
    const u = Math.min(1, t);
    r = Math.round(255 - 57 * u);
    g = Math.round(255 - 215 * u);
    b = Math.round(255 - 215 * u);
  } else {
    const u = Math.min(1, -t);
    r = Math.round(255 - 225 * u);
    g = Math.round(255 - 185 * u);
    b = Math.round(255 - 55 * u);
  }
  return `rgb(${r},${g},${b})`;
}

function drawField(field, n, pads) {
  const cv = els.canvas;
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  ctx.clearRect(0, 0, W, H);
  if (!field || !n) { els.canvasEmpty.classList.remove("hidden"); return; }
  els.canvasEmpty.classList.add("hidden");

  let scale = 1e-12;
  for (let i = 0; i < field.length; ++i) scale = Math.max(scale, Math.abs(field[i]));

  // Cell-exact rendering: field[ix*n+iy], ix indexes x (outer), iy y (inner).
  const N = n + 1;
  const cw = W / N, ch = H / N;
  for (let ix = 0; ix < n; ++ix) {
    for (let iy = 0; iy < n; ++iy) {
      const w = field[ix * n + iy];
      ctx.fillStyle = colorFor(w / scale);
      // dual-cell mapping around interior node global index (ix+1, iy+1)
      const x0 = (ix + 0.5) * cw;
      const x1 = (ix + 1.5) * cw;
      const yLow = (iy + 0.5) / N;       // mirror y lower edge
      const yHigh = (iy + 1.5) / N;     // mirror y upper edge
      const top = (1 - yHigh) * H;
      const bottom = (1 - yLow) * H;
      ctx.fillRect(x0, top, x1 - x0 + 0.6, bottom - top + 0.6);
    }
  }

  // mirror border
  ctx.strokeStyle = "#16233a";
  ctx.lineWidth = 2;
  ctx.strokeRect(1, 1, W - 2, H - 2);

  // pads overlay
  const list = pads && pads.length ? pads : rows;
  list.forEach((p, i) => {
    const x = Number(p.x), y = Number(p.y);
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    const px = (x - PAD_SIDE / 2) * W;
    const py = (1 - (y + PAD_SIDE / 2)) * H;
    const pw = PAD_SIDE * W, ph = PAD_SIDE * H;
    const stuck = !!p.stuck;
    ctx.fillStyle = stuck ? "rgba(179,38,30,0.16)" : "rgba(31,94,255,0.12)";
    ctx.strokeStyle = stuck ? "#b3261e" : "#1f5eff";
    ctx.lineWidth = stuck ? 2.4 : 1.8;
    ctx.setLineDash(stuck ? [7, 4] : []);
    ctx.beginPath();
    ctx.rect(px, py, pw, ph);
    ctx.fill();
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.font = "bold 13px monospace";
    const label = `P${i + 1}`;
    const tw = ctx.measureText(label).width + 8;
    ctx.fillStyle = stuck ? "#b3261e" : "#1f5eff";
    ctx.fillRect(px + 2, py + 2, tw, 17);
    ctx.fillStyle = "#fff";
    ctx.fillText(label, px + 6, py + 14);
  });
}

// ---------------- event log ----------------
function renderEvents() {
  const evs = session ? session.events : [];
  els.eventLog.innerHTML = "";
  if (!evs.length) {
    const li = document.createElement("li");
    li.className = "muted";
    li.textContent = "暂无事件。";
    els.eventLog.appendChild(li);
    return;
  }
  [...evs].reverse().forEach((e) => {
    const li = document.createElement("li");
    li.className = "kind-" + (e.kind || "info");
    const t = document.createElement("span");
    t.className = "t";
    t.textContent = e.t || "";
    const m = document.createElement("span");
    m.className = "msg";
    m.textContent = e.message;
    li.appendChild(t); li.appendChild(m);
    els.eventLog.appendChild(li);
  });
}

function renderAll() {
  renderPadRows();
  renderResults();
  renderEvents();
  if (session) {
    els.healthText.textContent = `C++ 求解库 v${session.solver_version || "?"} · 服务在线`;
    els.healthDot.className = "dot ok";
  }
}

// ---------------- actions ----------------
function setBusy(on, label) {
  busy = on;
  els.engageBtn.disabled = on;
  els.engageBtn.textContent = on ? (label || "求解中…") : "求解并挂接";
}

async function doEngage() {
  if (busy) return;
  clearBanner();
  const q = parseFloat(els.q.value);
  const F = parseFloat(els.F.value);
  const limit = parseFloat(els.limit.value);
  if (!Number.isFinite(q)) { showBanner("error", "请输入有效的仰角载荷 q（可为负数）。"); return; }
  if (!Number.isFinite(F) || F <= 0) { showBanner("error", ERROR_TEXT.invalid_limit); return; }
  if (!Number.isFinite(limit) || limit <= 0) { showBanner("error", ERROR_TEXT.invalid_limit); return; }
  const pads = rows.map((r) => ({
    x: parseFloat(r.x), y: parseFloat(r.y),
    stuck: !!r.stuck,
    locked_force: r.stuck ? r.locked_force : null,
  }));
  setBusy(true);
  try {
    const data = await api("/api/console/engage", { q, F, rms_limit: limit, pads });
    if (data && data.state) session = data.state;
    if (!data || data.ok === false) {
      const code = data && (data.error_code || (data.solver && data.solver.error_code));
      const msg = data && (data.error || (data.solver && data.solver.error));
      showBanner("error", errorText(code, msg));
    } else if (data.committed && data.accepted) {
      hideCandidate();
      syncRowsFromState();
      renderAll();
      const s = data.solver;
      showBanner("ok", `挂接成功：全镜 RMS = ${Number(s.rms).toFixed(4)} ≤ ${limit}。各垫出力已显示；可对已挂接垫标记卡滞。`);
    } else if (data.ok && data.accepted === false) {
      // Over-limit rejection: server kept the previous committed state.
      syncRowsFromState();
      renderAll();
      const cand = data.solver;
      showCandidate(cand, limit);
      showBanner("reject",
        `超限拒收：在当前卡滞锁死条件下，最优 RMS = ${Number(cand.rms).toFixed(4)} > 上限 ${limit}。\n` +
        `本次未挂接，原挂接配置与出力保持不变。候选中垫出力 ${fmtNum(cand.forces[0], 2)}。`);
    } else {
      renderAll();
    }
  } catch (err) {
    showBanner("error", "无法连接调镜台服务：" + err.message + "。请确认 Docker Compose 或 server/app.py 已启动。");
  } finally {
    setBusy(false);
  }
}

async function doStick(index) {
  if (index === null || index === undefined) return;
  clearBanner();
  try {
    const data = await api("/api/console/stick", { index });
    if (data.ok) { session = data.state; syncRowsFromState(); renderAll(); showBanner("info", "该垫已卡滞，当前出力被锁死；切换 q 后重算将跳过该垫。"); }
    else showBanner("error", errorText(data.error_code, data.error));
  } catch (err) { showBanner("error", err.message); }
}

async function doUnstick(index) {
  if (index === null || index === undefined) return;
  clearBanner();
  try {
    const data = await api("/api/console/unstick", { index });
    if (data.ok) { session = data.state; syncRowsFromState(); renderAll(); showBanner("info", "已解除卡滞，该垫恢复为可优化。"); }
    else showBanner("error", errorText(data.error_code, data.error));
  } catch (err) { showBanner("error", err.message); }
}

async function doReset() {
  clearBanner();
  try {
    const data = await api("/api/console/reset", {});
    if (data.ok) { session = data.state; syncRowsFromState(); hideCandidate(); renderAll(); showBanner("info", "已复位：清空挂接结果与全部卡滞锁死，垫位与限值保留。"); }
  } catch (err) { showBanner("error", err.message); }
}

async function doLoadSample() {
  clearBanner();
  try {
    const data = await api("/api/console/defaults", {});
    if (data.ok) {
      session = data.state;
      syncRowsFromState();
      hideCandidate();
      els.q.value = "1000";
      renderAll();
      showBanner("info", "已载入题述样例：(0.5,0.5) 与距其 0.25 的四正交垫，F=100，RMS 上限 0.035，q=1000。点击「求解并挂接」。");
    }
  } catch (err) { showBanner("error", err.message); }
}

// ---------------- wiring ----------------
els.engageBtn.addEventListener("click", doEngage);
els.resetBtn.addEventListener("click", doReset);
els.sampleBtn.addEventListener("click", doLoadSample);
els.addPadBtn.addEventListener("click", () => {
  if (rows.length >= 9) { showBanner("error", ERROR_TEXT.invalid_pad_count); return; }
  rows.push({ index: null, x: 0.15, y: 0.15, stuck: false, locked_force: null, force: null });
  dirty = true;
  renderPadRows();
});
[els.F, els.limit].forEach((inp) => inp.addEventListener("input", () => { dirty = true; }));
els.q.addEventListener("keydown", (e) => { if (e.key === "Enter") doEngage(); });

async function checkHealth() {
  try {
    const h = await api("/api/health");
    els.healthDot.className = "dot ok";
    els.healthText.textContent = `C++ 求解库 v${h.solver_version} · 服务在线 · 内存预算 32 MiB`;
  } catch (_) {
    els.healthDot.className = "dot bad";
    els.healthText.textContent = "服务不可达";
  }
}

(async function init() {
  await checkHealth();
  try {
    await refreshState();
  } catch (err) {
    showBanner("error", "无法加载控制台状态：" + err.message);
    renderPadRows();
  }
})();
