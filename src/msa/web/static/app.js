"use strict";

const $ = (s) => document.querySelector(s);
const krw = (v) => (v == null ? "-" : Math.round(Number(v)).toLocaleString("ko-KR"));
const num = (v, d = 2) =>
  v == null ? "-" : Number(v).toLocaleString("ko-KR", { minimumFractionDigits: 0, maximumFractionDigits: d });
const pct = (v) => (v == null ? "-" : (Number(v) * 100).toFixed(2) + "%");
const signed = (v, f) => (v == null ? "-" : (Number(v) > 0 ? "+" : "") + f(v));
const tone = (v) => (v == null || Number(v) === 0 ? "" : Number(v) > 0 ? "up" : "down");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const color = (k) => `var(--c-${k})`;

const state = { view: null, status: null, filter: "ALL", sort: "value_krw", asc: false, labels: {} };

async function api(url, opts = {}) {
  const r = await fetch(url, { ...opts, headers: { "Content-Type": "application/json", "X-MSA": "1", ...(opts.headers || {}) } });
  if (!r.ok) {
    let msg = r.status + " " + r.statusText;
    try { const d = await r.json(); if (d.detail) msg = typeof d.detail === "string" ? d.detail : JSON.stringify(d.detail); } catch (_) {}
    throw new Error(msg);
  }
  return r.json();
}

function showError(e) {
  const box = $("#error");
  box.hidden = !e;
  if (e) box.textContent = "오류: " + e.message;
}

async function loadStatus() {
  const s = await api("/api/status");
  state.status = s;
  s.asset_classes.forEach((c) => (state.labels[c.key] = c.label));
  const src = $("#badge-source");
  src.textContent = s.mock ? "모의 데이터" : "실데이터";
  src.className = "badge" + (s.mock ? " warn" : "");
  const tr = $("#badge-trading");
  tr.textContent = s.trading_enabled ? "실주문 켜짐" : "실주문 꺼짐";
  tr.className = "badge " + (s.trading_enabled ? "live" : "safe");
  $("#manual-form [name=asset_class]").innerHTML = s.asset_classes
    .filter((c) => !c.key.startsWith("STOCK"))
    .concat(s.asset_classes.filter((c) => c.key.startsWith("STOCK")))
    .map((c) => `<option value="${c.key}">${esc(c.label)}</option>`).join("");
}

function renderHeader(v) {
  $("#source-chips").innerHTML = v.sources
    .map((s) => `<span class="chip ${s.ok ? "" : "bad"}" title="${esc(s.ok ? s.count + "개 자산" : s.error)}">${esc(s.label)}</span>`)
    .join("");
  const errs = v.sources.filter((s) => !s.ok).map((s) => `${s.label}: ${s.error}`);
  const hints = errs.some((e) => /ip|IP/.test(e)) ? " (허용 IP 등록을 확인하세요)" : "";
  const warn = [...errs.map((e) => "연동 실패 · " + e + hints), ...v.warnings];
  $("#warnings").hidden = !warn.length;
  $("#warnings").innerHTML = warn.map(esc).join("<br>");
  $("#asof").textContent = new Date(v.as_of).toLocaleString("ko-KR") + " 기준";
}

function renderSummary(v) {
  $("#total-value").textContent = krw(v.total_value_krw) + "원";
  const pl = $("#total-pl");
  pl.textContent = `${signed(v.total_pl_krw, krw)}원 (${signed(v.total_pl_rate, pct)})`;
  pl.className = "sub " + tone(v.total_pl_krw);
  $("#total-cost").textContent = krw(v.total_cost_krw) + "원";
  $("#fx").textContent = v.usd_krw ? num(v.usd_krw) + "원" : "-";
}

function renderClasses(v) {
  $("#class-bar").innerHTML = v.by_class
    .map((b) => `<div style="width:${Number(b.weight) * 100}%;background:${color(b.key)}" title="${esc(b.label)} ${pct(b.weight)}"></div>`)
    .join("");
  $("#class-legend").innerHTML = v.by_class
    .map((b) => `<div><span class="dot" style="background:${color(b.key)}"></span><b>${esc(b.label)} ${pct(b.weight)}</b>
      <span class="muted"> ${krw(b.value_krw)}원${b.pl_rate != null ? " · " : ""}</span><span class="${tone(b.pl_krw)}">${b.pl_rate != null ? signed(b.pl_rate, pct) : ""}</span></div>`)
    .join("");
  $("#source-legend").innerHTML = "출처별: " + v.by_source.map((b) => `${esc(b.label)} ${krw(b.value_krw)}원 (${pct(b.weight)})`).join(" · ");
}

function renderFilters(v) {
  const present = [...new Set(v.positions.map((p) => p.asset_class))];
  const order = (state.status?.asset_classes || []).map((c) => c.key).filter((k) => present.includes(k));
  if (state.filter !== "ALL" && !present.includes(state.filter)) state.filter = "ALL";
  $("#filters").innerHTML = ["ALL", ...order]
    .map((k) => `<button type="button" data-filter="${k}" class="${state.filter === k ? "on" : ""}">${k === "ALL" ? "전체" : esc(state.labels[k])}</button>`)
    .join("");
  $("#filters").querySelectorAll("button").forEach((b) =>
    b.addEventListener("click", () => { state.filter = b.dataset.filter; renderFilters(state.view); renderPositions(); })
  );
}

function renderPositions() {
  const v = state.view;
  if (!v) return;
  const srcLabel = Object.fromEntries(v.sources.map((s) => [s.name, s.label]));
  let rows = v.positions.filter((p) => state.filter === "ALL" || p.asset_class === state.filter);
  const k = state.sort;
  rows = rows.slice().sort((a, b) => {
    const x = k === "name" ? a.name : Number(a[k] ?? -Infinity);
    const y = k === "name" ? b.name : Number(b[k] ?? -Infinity);
    const c = x < y ? -1 : x > y ? 1 : 0;
    return state.asc ? c : -c;
  });
  const price = (p, x) =>
    x == null ? "-" : p.currency === "USD" ? "$" + Number(x).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : num(x, x < 100 ? 4 : 0);
  $("#positions tbody").innerHTML = rows
    .map((p) => `<tr>
      <td><span class="cls" style="background:${color(p.asset_class)}">${esc(state.labels[p.asset_class] || p.asset_class)}</span>${esc(p.name)}${p.symbol && !p.manual_id && p.symbol !== p.name ? `<span class="sym">${esc(p.symbol)}</span>` : ""}<span class="src">${esc(srcLabel[p.source] || p.source)}</span>${p.note && !p.manual_id ? `<span class="src">· ${esc(p.note)}</span>` : ""}</td>
      <td class="num">${p.quantity == null ? "-" : num(p.quantity, 8)}</td>
      <td class="num">${price(p, p.avg_price)}</td>
      <td class="num">${price(p, p.last_price)}</td>
      <td class="num">${krw(p.value_krw)}</td>
      <td class="num ${tone(p.pl_krw)}">${signed(p.pl_krw, krw)}</td>
      <td class="num ${tone(p.pl_rate)}">${signed(p.pl_rate, pct)}</td>
      <td class="num">${pct(p.weight)}<span class="wbar"><i style="width:${Math.min(100, Number(p.weight) * 100)}%;background:${color(p.asset_class)}"></i></span></td>
    </tr>`)
    .join("") || `<tr><td colspan="8" class="muted" style="text-align:center">자산이 없습니다. 아래에서 직접 입력하거나 .env 에 연동 키를 넣어 주세요.</td></tr>`;
  document.querySelectorAll("#positions th").forEach((th) => {
    th.classList.toggle("sorted", th.dataset.sort === state.sort);
    th.classList.toggle("asc", th.dataset.sort === state.sort && state.asc);
  });
}

function renderHistory(rows) {
  const el = $("#history");
  if (rows.length < 2) {
    el.innerHTML = `<div class="empty">스냅샷이 ${rows.length}일치 쌓였습니다. 이틀 이상 쌓이면 추이가 그려집니다.</div>`;
    return;
  }
  const W = 1000, H = 260, L = 70, R = 16, T = 16, B = 28;
  const vals = rows.flatMap((r) => [r.total_value_krw, r.total_cost_krw]);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.1 || hi * 0.05 || 1; lo -= pad; hi += pad;
  const X = (i) => L + (i / (rows.length - 1)) * (W - L - R);
  const Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const line = (key) => rows.map((r, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(r[key]).toFixed(1)}`).join("");
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => lo + t * (hi - lo));
  const fmtAxis = (v) => (v >= 1e8 ? (v / 1e8).toFixed(2) + "억" : Math.round(v / 1e4).toLocaleString("ko-KR") + "만");
  const xi = [0, Math.floor((rows.length - 1) / 2), rows.length - 1];
  const last = rows[rows.length - 1];
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="총자산과 투자원금 추이">
    ${ticks.map((v) => `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/>
      <text x="${L - 8}" y="${Y(v) + 4}" text-anchor="end" font-size="12" fill="var(--muted)">${fmtAxis(v)}</text>`).join("")}
    ${xi.map((i) => `<text x="${X(i)}" y="${H - 6}" text-anchor="middle" font-size="12" fill="var(--muted)">${rows[i].day.slice(5)}</text>`).join("")}
    <path d="${line("total_cost_krw")}" fill="none" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="4 4"/>
    <path d="${line("total_value_krw")}" fill="none" stroke="var(--accent)" stroke-width="2.5"/>
    <circle cx="${X(rows.length - 1)}" cy="${Y(last.total_value_krw)}" r="4" fill="var(--accent)"/>
    <text x="${L + 8}" y="${T + 12}" font-size="12" fill="var(--accent)">— 총자산</text>
    <text x="${L + 80}" y="${T + 12}" font-size="12" fill="var(--muted)">- - 투자원금</text>
  </svg>`;
}

// ---- 직접 입력 자산 ----
async function loadManual() {
  const rows = await api("/api/manual-assets");
  $("#manual-table tbody").innerHTML = rows
    .map((a) => `<tr data-id="${a.id}">
      <td><span class="cls" style="background:${color(a.asset_class)}">${esc(state.labels[a.asset_class])}</span></td>
      <td>${esc(a.name)}</td>
      <td class="num">${a.currency === "USD" ? "$" + num(a.value) : krw(a.value) + "원"}</td>
      <td class="num">${a.cost == null ? "-" : a.currency === "USD" ? "$" + num(a.cost) : krw(a.cost) + "원"}</td>
      <td class="muted">${esc(a.note || "")}</td>
      <td class="muted">${esc(a.updated_at.slice(0, 10))}</td>
      <td class="num"><button type="button" class="link" data-act="edit">수정</button><button type="button" class="link danger" data-act="del">삭제</button></td>
    </tr>`)
    .join("") || `<tr><td colspan="7" class="muted" style="text-align:center">아직 없습니다</td></tr>`;
  $("#manual-table tbody").querySelectorAll("button").forEach((b) =>
    b.addEventListener("click", async () => {
      const id = Number(b.closest("tr").dataset.id);
      const a = rows.find((r) => r.id === id);
      if (b.dataset.act === "edit") return fillForm(a);
      if (!window.confirm(`'${a.name}' 을(를) 삭제할까요?`)) return;
      try { await api(`/api/manual-assets/${id}`, { method: "DELETE" }); await reloadAll(); } catch (e) { showError(e); }
    })
  );
}

function fillForm(a) {
  const f = $("#manual-form");
  f.id.value = a ? a.id : "";
  f.asset_class.value = a ? a.asset_class : "REAL_ESTATE";
  f.name.value = a ? a.name : "";
  f.currency.value = a ? a.currency : "KRW";
  f.value.value = a ? Number(a.value) : "";
  f.cost.value = a && a.cost != null ? Number(a.cost) : "";
  f.note.value = a ? a.note || "" : "";
  f.querySelector("button[type=submit]").textContent = a ? "저장" : "추가";
  $("#manual-cancel").hidden = !a;
  if (a) f.scrollIntoView({ behavior: "smooth", block: "center" });
}

$("#manual-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const clean = (s) => s.replace(/[,\s원$]/g, "");
  const body = {
    asset_class: f.asset_class.value, name: f.name.value.trim(), currency: f.currency.value,
    value: clean(f.value.value), cost: clean(f.cost.value) || null, note: f.note.value.trim() || null,
  };
  try {
    if (f.id.value) await api(`/api/manual-assets/${f.id.value}`, { method: "PUT", body: JSON.stringify(body) });
    else await api("/api/manual-assets", { method: "POST", body: JSON.stringify(body) });
    fillForm(null);
    await reloadAll();
  } catch (e) { showError(e); }
});
$("#manual-cancel").addEventListener("click", () => fillForm(null));

// ---- 공통 ----
async function load(force = false) {
  const btn = $("#refresh");
  btn.disabled = true;
  try {
    const v = await api("/api/portfolio" + (force ? "?refresh=true" : ""));
    state.view = v;
    renderHeader(v); renderSummary(v); renderClasses(v); renderFilters(v); renderPositions();
    renderHistory(await api("/api/history?days=365"));
    showError(null);
  } catch (e) {
    showError(e);
  } finally {
    btn.disabled = false;
  }
}
async function reloadAll() { await Promise.all([load(true), loadManual()]); }

document.querySelectorAll("#positions th").forEach((th) =>
  th.addEventListener("click", () => {
    const k = th.dataset.sort;
    state.asc = state.sort === k ? !state.asc : k === "name";
    state.sort = k; renderPositions();
  })
);
$("#refresh").addEventListener("click", () => load(true));

loadStatus().then(() => { fillForm(null); loadManual(); load(); }).catch(showError);
setInterval(() => { if (!document.hidden) load(); }, 60_000);
