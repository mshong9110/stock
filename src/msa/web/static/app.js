"use strict";

const $ = (s) => document.querySelector(s);
const krw = (v) => (v == null ? "-" : Math.round(Number(v)).toLocaleString("ko-KR"));
const num = (v, d = 2) =>
  v == null ? "-" : Number(v).toLocaleString("ko-KR", { minimumFractionDigits: 0, maximumFractionDigits: d });
const pct = (v) => (v == null ? "-" : (Number(v) * 100).toFixed(2) + "%");
const signed = (v, f) => (v == null ? "-" : (Number(v) > 0 ? "+" : "") + f(v));
const tone = (v) => (v == null || Number(v) === 0 ? "" : Number(v) > 0 ? "up" : "down");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const MARKET_NAME = { KR: "국내", US: "미국" };
const state = { view: null, filter: "ALL", sort: "value_krw", asc: false };

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) {
    let msg = r.status + " " + r.statusText;
    try { const d = await r.json(); if (d.detail) msg = d.detail.code ? `${d.detail.code} ${d.detail.message || ""}` : JSON.stringify(d.detail); } catch (_) {}
    throw new Error(msg);
  }
  return r.json();
}

function showError(e) {
  const box = $("#error");
  if (!e) { box.hidden = true; return; }
  let hint = "";
  if (/ip-not-allowed/.test(e.message)) hint = " 토스증권 WTS > 설정 > Open API > 허용 IP 에 이 PC의 공인 IP를 등록하세요.";
  box.textContent = "데이터를 불러오지 못했습니다: " + e.message + hint;
  box.hidden = false;
}

async function loadStatus() {
  const s = await getJSON("/api/status");
  const src = $("#badge-source");
  src.textContent = s.mock ? "모의 데이터" : "토스증권 실계좌";
  src.className = "badge" + (s.mock ? " warn" : "");
  const tr = $("#badge-trading");
  tr.textContent = s.trading_enabled ? "실주문 켜짐" : "실주문 꺼짐";
  tr.className = "badge " + (s.trading_enabled ? "live" : "safe");
}

function renderSummary(v) {
  $("#total-value").textContent = krw(v.total_value_krw) + "원";
  const pl = $("#total-pl");
  pl.textContent = `${signed(v.total_pl_krw, krw)}원 (${signed(v.total_pl_rate, pct)})`;
  pl.className = "sub " + tone(v.total_pl_krw);
  $("#total-cost").textContent = krw(v.total_cost_krw) + "원";
  $("#fx").textContent = Number(v.usd_krw) ? num(v.usd_krw) + "원" : "-";
  $("#asof").textContent = new Date(v.as_of).toLocaleString("ko-KR") + " 기준";
}

function renderMarkets(v) {
  const color = { KR: "var(--kr)", US: "var(--us)" };
  $("#market-bar").innerHTML = v.by_market
    .map((b) => `<div style="width:${Number(b.weight) * 100}%;background:${color[b.key]}" title="${MARKET_NAME[b.key]} ${pct(b.weight)}"></div>`)
    .join("");
  $("#market-legend").innerHTML = v.by_market
    .map((b) => `<div><span class="dot" style="background:${color[b.key]}"></span><b>${MARKET_NAME[b.key]} ${pct(b.weight)}</b>
      <span class="muted"> ${krw(b.value_krw)}원 · </span><span class="${tone(b.pl_krw)}">${signed(b.pl_rate, pct)}</span></div>`)
    .join("");
}

function renderPositions() {
  const v = state.view;
  if (!v) return;
  let rows = v.positions.filter((p) => state.filter === "ALL" || p.market === state.filter);
  const k = state.sort;
  rows = rows.slice().sort((a, b) => {
    const x = k === "name" ? a.name : Number(a[k] ?? -Infinity);
    const y = k === "name" ? b.name : Number(b[k] ?? -Infinity);
    const c = x < y ? -1 : x > y ? 1 : 0;
    return state.asc ? c : -c;
  });
  const priceFmt = (p, v) =>
    v == null ? "-" : p.currency === "USD" ? "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : num(v, 0);
  $("#positions tbody").innerHTML = rows
    .map((p) => `<tr>
      <td><span class="mkt ${esc(p.market)}">${MARKET_NAME[p.market] || esc(p.market)}</span>${esc(p.name)}<span class="sym">${esc(p.symbol)}</span></td>
      <td class="num">${num(p.quantity, 6)}</td>
      <td class="num">${priceFmt(p, p.avg_price)}</td>
      <td class="num">${priceFmt(p, p.last_price)}</td>
      <td class="num">${krw(p.value_krw)}</td>
      <td class="num ${tone(p.pl_krw)}">${signed(p.pl_krw, krw)}</td>
      <td class="num ${tone(p.pl_rate)}">${signed(p.pl_rate, pct)}</td>
      <td class="num">${pct(p.weight)}<span class="wbar"><i style="width:${Math.min(100, Number(p.weight) * 100)}%"></i></span></td>
    </tr>`)
    .join("") || `<tr><td colspan="8" class="muted" style="text-align:center">보유 종목이 없습니다</td></tr>`;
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
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="평가금액과 투자원금 추이">
    ${ticks.map((v) => `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/>
      <text x="${L - 8}" y="${Y(v) + 4}" text-anchor="end" font-size="12" fill="var(--muted)">${fmtAxis(v)}</text>`).join("")}
    ${xi.map((i) => `<text x="${X(i)}" y="${H - 6}" text-anchor="middle" font-size="12" fill="var(--muted)">${rows[i].day.slice(5)}</text>`).join("")}
    <path d="${line("total_cost_krw")}" fill="none" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="4 4"/>
    <path d="${line("total_value_krw")}" fill="none" stroke="var(--accent)" stroke-width="2.5"/>
    <circle cx="${X(rows.length - 1)}" cy="${Y(last.total_value_krw)}" r="4" fill="var(--accent)"/>
    <text x="${L + 8}" y="${T + 12}" font-size="12" fill="var(--accent)">— 평가금액</text>
    <text x="${L + 92}" y="${T + 12}" font-size="12" fill="var(--muted)">- - 투자원금</text>
  </svg>`;
}

async function load(force = false) {
  const btn = $("#refresh");
  btn.disabled = true;
  try {
    const v = await getJSON("/api/portfolio" + (force ? "?refresh=true" : ""));
    state.view = v;
    renderSummary(v); renderMarkets(v); renderPositions();
    renderHistory(await getJSON("/api/history?days=365"));
    showError(null);
  } catch (e) {
    showError(e);
  } finally {
    btn.disabled = false;
  }
}

document.querySelectorAll(".filters button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll(".filters button").forEach((x) => x.classList.toggle("on", x === b));
    state.filter = b.dataset.filter; renderPositions();
  })
);
document.querySelectorAll("#positions th").forEach((th) =>
  th.addEventListener("click", () => {
    const k = th.dataset.sort;
    state.asc = state.sort === k ? !state.asc : k === "name";
    state.sort = k; renderPositions();
  })
);
$("#refresh").addEventListener("click", () => load(true));

loadStatus().catch(showError);
load();
setInterval(() => { if (!document.hidden) load(); }, 60_000);
