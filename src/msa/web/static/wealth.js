"use strict";
// 자산 관리 확장 화면: 추이, 리밸런싱, 순자산·부채, 현금흐름, 세금, 부동산.
// app.js 의 공용 함수($, api, krw, pct, esc, signed, tone, showView, reloadAll)를 씁니다.

const W = { meta: null, days: 365, history: null, year: new Date().getFullYear(), regions: [], complexes: [] };
const TABS = [
  ["trend", "자산 추이"], ["alloc", "배분·리밸런싱"], ["debt", "순자산·부채"],
  ["cash", "현금흐름"], ["tax", "세금"], ["re", "부동산 시세"],
];
const won = (v) => (v == null ? "-" : krw(v) + "원");
const eok = (v) => {
  const n = Number(v), a = Math.abs(n);
  if (a >= 1e8) return (n / 1e8).toFixed(a >= 1e10 ? 0 : 2).replace(/\.?0+$/, "") + "억";
  if (a >= 1e4) return Math.round(n / 1e4).toLocaleString("ko-KR") + "만";
  return Math.round(n).toLocaleString("ko-KR");
};
const clean = (s) => String(s ?? "").replace(/[,\s원$%]/g, "");
const msg = (e) => showError(e);

// ---- 공용: 툴팁 -------------------------------------------------------------
const tip = document.createElement("div");
tip.className = "tip"; tip.hidden = true;
document.body.appendChild(tip);
function showTip(ev, html) {
  tip.innerHTML = html; tip.hidden = false;
  const r = tip.getBoundingClientRect();
  let x = ev.clientX + 14, y = ev.clientY + 14;
  if (x + r.width > innerWidth - 8) x = ev.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = ev.clientY - r.height - 14;
  tip.style.left = x + "px"; tip.style.top = y + "px";
}
const hideTip = () => (tip.hidden = true);

// ---- 공용: 차트 (SVG) -----------------------------------------------------------
function lineChart(el, rows, series, opts = {}) {
  if (rows.length < 2) {
    el.innerHTML = `<div class="empty">기록이 ${rows.length}일치 있습니다. 이틀 이상 쌓이면 그래프가 그려집니다.</div>`;
    return;
  }
  const Wd = 1000, H = 280, L = 64, R = 16, T = 30, B = 28;
  const vals = rows.flatMap((r) => series.map((s) => r[s.key]));
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.05 || 1; lo -= pad; hi += pad;
  const X = (i) => L + (i / (rows.length - 1)) * (Wd - L - R);
  const Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const path = (k) => rows.map((r, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(r[k]).toFixed(1)}`).join("");
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => lo + t * (hi - lo));
  const xi = [0, Math.floor((rows.length - 1) / 3), Math.floor((2 * (rows.length - 1)) / 3), rows.length - 1];
  const last = rows[rows.length - 1];
  el.innerHTML = `<svg viewBox="0 0 ${Wd} ${H}" role="img" aria-label="${esc(opts.label || "추이")}">
    ${ticks.map((v) => `<line x1="${L}" x2="${Wd - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/>
      <text x="${L - 8}" y="${Y(v) + 4}" text-anchor="end" class="ax">${eok(v)}</text>`).join("")}
    ${xi.map((i, j) => `<text x="${X(i)}" y="${H - 6}" text-anchor="${j === 0 ? "start" : j === xi.length - 1 ? "end" : "middle"}" class="ax">${rows[i].day.slice(2).replace(/-/g, ".")}</text>`).join("")}
    ${series.map((s) => `<path d="${path(s.key)}" fill="none" stroke="${s.color}" stroke-width="2" ${s.dash ? 'stroke-dasharray="5 4"' : ""} stroke-linejoin="round"/>`).join("")}
    ${series.filter((s) => !s.dash).map((s) => `<circle cx="${X(rows.length - 1)}" cy="${Y(last[s.key])}" r="4" fill="${s.color}" stroke="var(--card)" stroke-width="2"/>`).join("")}
    ${series.map((s, i) => `<g transform="translate(${L + 4 + i * 110},12)"><line x1="0" x2="18" y1="0" y2="0" stroke="${s.color}" stroke-width="2" ${s.dash ? 'stroke-dasharray="5 4"' : ""}/><text x="24" y="4" class="ax ink">${esc(s.label)}</text></g>`).join("")}
    <line class="xh" x1="0" x2="0" y1="${T}" y2="${H - B}" stroke="var(--muted)" stroke-width="1" visibility="hidden"/>
    <rect x="${L}" y="${T}" width="${Wd - L - R}" height="${H - T - B}" fill="transparent" class="hit"/>
  </svg>`;
  const svg = el.querySelector("svg"), xh = svg.querySelector(".xh");
  svg.querySelector(".hit").addEventListener("mousemove", (ev) => {
    const b = svg.getBoundingClientRect();
    const px = ((ev.clientX - b.left) / b.width) * Wd;
    const i = Math.max(0, Math.min(rows.length - 1, Math.round(((px - L) / (Wd - L - R)) * (rows.length - 1))));
    xh.setAttribute("x1", X(i)); xh.setAttribute("x2", X(i)); xh.setAttribute("visibility", "visible");
    const r = rows[i];
    showTip(ev, `<b>${r.day}</b>` + series.map((s) => `<div><i class="sw" style="background:${s.color}"></i>${esc(s.label)} <b>${won(r[s.key])}</b></div>`).join(""));
  });
  svg.querySelector(".hit").addEventListener("mouseleave", () => { xh.setAttribute("visibility", "hidden"); hideTip(); });
}

// 막대: items = [{label, value, tip}], 양수는 상승색, 음수는 하락색 (pos/neg 색 지정 가능)
function barChart(el, items, opts = {}) {
  if (!items.length) { el.innerHTML = `<div class="empty">${esc(opts.empty || "데이터가 없습니다")}</div>`; return; }
  const Wd = 1000, H = opts.height || 220, L = 64, R = 16, T = 16, B = 28;
  const vals = items.flatMap((d) => [d.value, d.value2 ?? 0, 0]);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (lo === hi) hi = lo + 1;
  const pad = (hi - lo) * 0.08; hi += pad; if (lo < 0) lo -= pad;
  const Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const slot = (Wd - L - R) / items.length;
  const pairs = items.some((d) => d.value2 != null);
  const bw = Math.min(pairs ? 18 : 28, slot * (pairs ? 0.32 : 0.6));
  const bar = (x, v, cls) => {
    const y0 = Y(0), y1 = Y(v), top = Math.min(y0, y1), h = Math.max(1, Math.abs(y1 - y0));
    return `<rect x="${x}" y="${top}" width="${bw}" height="${h}" rx="3" class="${cls}"/>`;
  };
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => lo + t * (hi - lo));
  const every = Math.ceil(items.length / 12);
  el.innerHTML = `<svg viewBox="0 0 ${Wd} ${H}" role="img" aria-label="${esc(opts.label || "막대 그래프")}">
    ${ticks.map((v) => `<line x1="${L}" x2="${Wd - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${L - 8}" y="${Y(v) + 4}" text-anchor="end" class="ax">${eok(v)}</text>`).join("")}
    <line x1="${L}" x2="${Wd - R}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--muted)"/>
    ${items.map((d, i) => {
      const cx = L + slot * i + slot / 2;
      const a = pairs ? bar(cx - bw - 1, d.value, opts.cls1 || "b-in") + bar(cx + 1, d.value2 ?? 0, opts.cls2 || "b-out")
                      : bar(cx - bw / 2, d.value, opts.single || (d.value >= 0 ? "b-up" : "b-down"));
      return `<g class="bh" data-i="${i}">${a}<rect x="${L + slot * i}" y="${T}" width="${slot}" height="${H - T - B}" fill="transparent"/>
        ${i % every === 0 ? `<text x="${cx}" y="${H - 6}" text-anchor="middle" class="ax">${esc(d.label)}</text>` : ""}</g>`;
    }).join("")}
  </svg>`;
  el.querySelectorAll(".bh").forEach((g) => {
    g.addEventListener("mousemove", (ev) => showTip(ev, items[Number(g.dataset.i)].tip));
    g.addEventListener("mouseleave", hideTip);
  });
}

// ---- 탭과 화면 붙이기 -----------------------------------------------------------
async function wealthBoot() {
  const html = await (await fetch("/static/wealth.html")).text();
  $("#view-dash").insertAdjacentHTML("afterend", html);
  const nav = $(".tabs"), settingsBtn = nav.querySelector('[data-view="settings"]');
  for (const [k, label] of TABS) {
    const b = document.createElement("button");
    b.type = "button"; b.dataset.view = k; b.textContent = label;
    b.addEventListener("click", () => showView(k));
    nav.insertBefore(b, settingsBtn);
  }
  W.meta = await api("/api/wealth/meta");
  const opt = (xs) => xs.map((x) => `<option value="${x.key}">${esc(x.label)}</option>`).join("");
  $("#db-form [name=kind]").innerHTML = opt(W.meta.liability_kinds);
  $("#cf-form [name=kind]").innerHTML = opt(W.meta.cashflow_kinds);
  $("#cf-form [name=tax_kind]").innerHTML = opt(W.meta.tax_kinds);
  $("#al-inputs").innerHTML = W.meta.alloc_groups.map((g) =>
    `<label>${esc(g.label)} %<input name="t_${g.key}" inputmode="decimal" data-g="${g.key}"></label>`).join("");
  bindTrend(); bindAlloc(); bindDebt(); bindCash(); bindTax(); bindRe();
  const h = location.hash.slice(1);
  if (TABS.some(([k]) => k === h)) showView(h);
}

const LOADERS = { trend: loadTrend, alloc: loadAlloc, debt: loadDebt, cash: loadCash, tax: loadTax, re: loadRe };
document.addEventListener("msa:view", (ev) => {
  const f = LOADERS[ev.detail];
  if (f) f().then(() => showError(null)).catch(msg);
});
function currentView() { return (document.querySelector(".tabs button.on") || {}).dataset?.view; }
function reloadCurrent() { const f = LOADERS[currentView()]; return f ? f().catch(msg) : null; }
// 대시보드의 새로고침 버튼을 다른 탭에서 눌러도 현재 탭을 다시 계산
$("#refresh").addEventListener("click", () => setTimeout(reloadCurrent, 300));

// 수정 가능한 표 공통: 폼 채우기/비우기
function fillGeneric(form, obj, fields) {
  form.id.value = obj ? obj.id : "";
  for (const k of fields) {
    const el = form[k];
    if (!el) continue;
    const v = obj ? obj[k] : null;
    if (el.tagName === "SELECT") { if (obj) el.value = v; else el.selectedIndex = el.dataset.default ? Number(el.dataset.default) : 0; }
    else el.value = v == null ? (el.defaultValue || "") : (typeof v === "number" || /^-?\d+(\.\d+)?$/.test(v) ? Number(v) : v);
  }
  form.querySelector("button[type=submit]").textContent = obj ? "저장" : "추가";
  form.querySelector("[data-cancel]").hidden = !obj;
  if (obj) form.scrollIntoView({ behavior: "smooth", block: "center" });
}

// ---- 자산 추이 ------------------------------------------------------------------
function bindTrend() {
  $("#tr-range").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    W.days = Number(b.dataset.days);
    $("#tr-range").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    renderTrend();
  }));
  $("#tr-snap").addEventListener("click", async (ev) => {
    ev.target.disabled = true;
    try { await api("/api/wealth/snapshot", { method: "POST" }); await loadTrend(); load(); }
    catch (e) { msg(e); } finally { ev.target.disabled = false; }
  });
}
async function loadTrend() {
  W.history = await api("/api/wealth/history");
  renderTrend();
}
function renderTrend() {
  const { daily, monthly } = W.history;
  const last = daily[daily.length - 1];
  $("#tr-net").textContent = last ? won(last.net_worth_krw) : "-";
  $("#tr-net-sub").innerHTML = last ? `총자산 ${won(last.total_value_krw)} · 부채 ${won(last.liabilities_krw)}` : "아직 기록이 없습니다";
  const cm = monthly[monthly.length - 1];
  $("#tr-month").innerHTML = cm ? `<span class="${tone(cm.gain_krw)}">${signed(cm.gain_krw, krw)}원</span>` : "-";
  $("#tr-month-sub").textContent = cm ? `수익률 ${signed(cm.return_rate, pct)} · ${cm.month}` : "-";
  const last12 = monthly.slice(-12);
  if (last12.length) {
    const comp = last12.reduce((a, m) => a * (1 + (m.return_rate || 0)), 1) - 1;
    const gain = last12.reduce((a, m) => a + m.gain_krw, 0);
    $("#tr-year").innerHTML = `<span class="${tone(comp)}">${signed(comp, pct)}</span>`;
    $("#tr-year-sub").textContent = `투자수익 ${signed(gain, krw)}원 · ${last12.length}개월`;
  }
  const rows = daily.slice(-W.days);
  lineChart($("#tr-line"), rows, [
    { key: "total_value_krw", label: "총자산", color: "var(--accent)" },
    { key: "net_worth_krw", label: "순자산", color: "var(--c-REAL_ESTATE)" },
    { key: "total_cost_krw", label: "투자원금", color: "var(--muted)", dash: true },
  ], { label: "총자산, 순자산, 투자원금 추이" });
  const ms = monthly.slice(-24);
  barChart($("#tr-bars"), ms.map((m) => ({
    label: m.month.slice(2).replace("-", "."), value: m.gain_krw,
    tip: `<b>${m.month}${m.partial ? " (첫 기록부터)" : ""}</b><div>투자수익 <b>${signed(m.gain_krw, krw)}원</b></div><div>수익률 ${signed(m.return_rate, pct)}</div><div class="muted">총자산 증감 ${signed(m.change_krw, krw)} · 원금 증감 ${signed(m.principal_change_krw, krw)}</div>`,
  })), { label: "월별 투자수익", empty: "월별 기록이 없습니다" });
  $("#tr-table tbody").innerHTML = monthly.slice().reverse().map((m) => `<tr>
    <td>${m.month}${m.partial ? ' <span class="muted">(첫 기록부터)</span>' : ""}</td>
    <td class="num">${krw(m.total_value_krw)}</td>
    <td class="num ${tone(m.change_krw)}">${signed(m.change_krw, krw)}</td>
    <td class="num">${signed(m.principal_change_krw, krw)}</td>
    <td class="num ${tone(m.gain_krw)}">${signed(m.gain_krw, krw)}</td>
    <td class="num ${tone(m.return_rate)}">${signed(m.return_rate, pct)}</td>
    <td class="num">${krw(m.net_worth_krw)}</td>
    <td class="num ${tone(m.net_change_krw)}">${signed(m.net_change_krw, krw)}</td></tr>`).join("")
    || `<tr><td colspan="8" class="muted center">아직 기록이 없습니다</td></tr>`;
}

// ---- 배분 · 리밸런싱 ---------------------------------------------------------------
function bindAlloc() {
  const f = $("#al-form");
  f.addEventListener("input", updateAllocSum);
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const targets = {};
    f.querySelectorAll("[data-g]").forEach((el) => (targets[el.dataset.g] = Number(clean(el.value) || 0)));
    try {
      const r = await api("/api/wealth/allocation/targets", { method: "PUT", body: JSON.stringify({
        targets, band: Number(clean(f.band.value) || 5), exclude_real_estate: f.exclude_real_estate.checked }) });
      renderAlloc(r, true);
    } catch (e) { msg(e); }
  });
  $("#al-extra").addEventListener("submit", (ev) => { ev.preventDefault(); loadAlloc(); });
}
function updateAllocSum() {
  const f = $("#al-form");
  let s = 0;
  f.querySelectorAll("[data-g]").forEach((el) => {
    if (f.exclude_real_estate.checked && el.dataset.g === "REAL_ESTATE") { el.disabled = true; return; }
    el.disabled = false; s += Number(clean(el.value) || 0);
  });
  const b = $("#al-sum");
  b.textContent = `합계 ${Math.round(s * 100) / 100}%`;
  b.className = Math.abs(s - 100) < 1e-6 ? "ok-t" : "down";
}
async function loadAlloc() {
  const extra = clean($("#al-extra").extra.value) || "0";
  renderAlloc(await api("/api/wealth/allocation?extra=" + encodeURIComponent(extra)), true);
}
function renderAlloc(a, fillForm) {
  const f = $("#al-form");
  if (fillForm) {
    f.band.value = a.band;
    f.exclude_real_estate.checked = a.exclude_real_estate;
    const byKey = Object.fromEntries(a.rows.map((r) => [r.key, r]));
    f.querySelectorAll("[data-g]").forEach((el) => { const r = byKey[el.dataset.g]; if (r) el.value = Number(r.target); });
    updateAllocSum();
  }
  const st = $("#al-status");
  st.textContent = !a.saved ? "기본값 (저장 전)" : a.needs_rebalance ? "리밸런싱 필요" : "목표 범위 안";
  st.className = "badge " + (!a.saved ? "warn" : a.needs_rebalance ? "live" : "safe");
  const max = Math.max(...a.rows.map((r) => Math.max(Number(r.weight) * 100, Number(r.target))), 1);
  $("#al-bars").innerHTML = a.rows.map((r) => {
    const cw = Number(r.weight) * 100, tw = Number(r.target);
    return `<div class="alrow ${r.out_of_band ? "oob" : ""}">
      <div class="alname">${esc(r.label)}</div>
      <div class="altrack">
        <div class="alnow" style="width:${(cw / max) * 100}%"></div>
        <div class="altgt" style="width:${(tw / max) * 100}%"></div>
      </div>
      <div class="alval"><b>${cw.toFixed(1)}%</b> <span class="muted">/ ${tw}%</span> <span class="${r.out_of_band ? "b" : "muted"}">${signed(r.drift_pp, (v) => Number(v).toFixed(1))}%p</span></div>
    </div>`;
  }).join("");
  const act = (v) => Number(v) === 0 ? "-" : `<span class="${Number(v) > 0 ? "up" : "down"}">${Number(v) > 0 ? "매수 " : "매도 "}${krw(Math.abs(Number(v)))}</span>`;
  $("#al-table tbody").innerHTML = a.rows.map((r) => `<tr class="${r.out_of_band ? "oob" : ""}">
    <td>${esc(r.label)}${r.out_of_band ? ' <span class="badge live">범위 밖</span>' : ""}</td>
    <td class="num">${krw(r.value_krw)}</td><td class="num">${pct(r.weight)}</td><td class="num">${Number(r.target)}%</td>
    <td class="num">${signed(r.drift_pp, (v) => Number(v).toFixed(2))}%p</td><td class="num">${krw(r.target_value_krw)}</td>
    <td class="num">${act(r.adjust_krw)}</td><td class="num">${Number(r.buy_only_krw) ? "매수 " + krw(r.buy_only_krw) : "-"}</td></tr>`).join("");
  $("#al-note").textContent = `계산 기준 금액 ${won(a.total_krw)}${a.exclude_real_estate ? " (부동산 제외)" : ""}. 모두 맞추려면 약 ${won(a.turnover_krw)} 를 옮겨야 합니다.`
    + (Number(a.extra_cash) ? ` 새로 넣을 ${won(a.extra_cash)} 은 '새 돈만으로 매수' 열처럼 나누면 팔지 않고 목표에 가까워집니다.` : " 새로 넣을 돈을 입력하면 팔지 않고 맞추는 방법도 계산합니다.")
    + " 매매는 자동으로 하지 않습니다.";
}

// ---- 순자산 · 부채 ---------------------------------------------------------------
const DEBT_FIELDS = ["kind", "name", "balance", "rate", "monthly_payment", "pay_day", "note"];
function bindDebt() {
  const f = $("#db-form");
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = { kind: f.kind.value, name: f.name.value.trim(), balance: clean(f.balance.value),
      rate: clean(f.rate.value) || null, monthly_payment: clean(f.monthly_payment.value) || null,
      pay_day: clean(f.pay_day.value) ? Number(clean(f.pay_day.value)) : null, note: f.note.value.trim() || null };
    try {
      await api("/api/wealth/liabilities" + (f.id.value ? "/" + f.id.value : ""), { method: f.id.value ? "PUT" : "POST", body: JSON.stringify(body) });
      fillGeneric(f, null, DEBT_FIELDS); await loadDebt();
    } catch (e) { msg(e); }
  });
  f.querySelector("[data-cancel]").addEventListener("click", () => fillGeneric(f, null, DEBT_FIELDS));
}
async function loadDebt() {
  const [s, rows] = await Promise.all([api("/api/wealth/summary"), api("/api/wealth/liabilities")]);
  $("#db-net").textContent = won(s.net_worth_krw);
  $("#db-net-sub").textContent = `총자산 ${won(s.assets_krw)} - 부채 ${won(s.liabilities_krw)}`;
  $("#db-debt").textContent = won(s.liabilities_krw);
  $("#db-ratio").textContent = s.debt_ratio == null ? "-" : `총자산 대비 ${pct(s.debt_ratio)}`;
  $("#db-monthly").textContent = won(s.monthly_payment_krw);
  $("#db-interest").textContent = won(s.annual_interest_krw);
  const A = Number(s.assets_krw) || 1, D = Number(s.liabilities_krw), N = Math.max(0, Number(s.net_worth_krw));
  $("#db-bar").innerHTML = `<div class="nwrow"><span>자산</span><div class="nwtrack"><i style="width:100%;background:var(--accent)"></i></div><b>${eok(A)}</b></div>
    <div class="nwrow"><span>부채 · 순자산</span><div class="nwtrack"><i style="width:${(D / A) * 100}%;background:var(--up)"></i><i style="width:${(N / A) * 100}%;background:var(--c-REAL_ESTATE)"></i></div><b>${eok(D)} · ${eok(N)}</b></div>`;
  $("#db-legend").innerHTML = s.by_kind.map((k) => `<div><b>${esc(k.label)}</b> <span class="muted">${won(k.value_krw)} (${pct(k.weight)})</span></div>`).join("")
    || `<div class="muted">입력한 부채가 없습니다</div>`;
  const lab = Object.fromEntries(W.meta.liability_kinds.map((k) => [k.key, k.label]));
  $("#db-table tbody").innerHTML = rows.map((x) => `<tr data-id="${x.id}">
    <td>${esc(lab[x.kind])}</td><td>${esc(x.name)}</td><td class="num">${won(x.balance)}</td>
    <td class="num">${x.rate == null ? "-" : Number(x.rate) + "%"}</td><td class="num">${x.monthly_payment == null ? "-" : won(x.monthly_payment)}</td>
    <td class="num">${x.pay_day ? x.pay_day + "일" : "-"}</td><td class="muted">${esc(x.note || "")}</td>
    <td class="num"><button type="button" class="link" data-act="edit">수정</button><button type="button" class="link danger" data-act="del">삭제</button></td></tr>`).join("")
    || `<tr><td colspan="8" class="muted center">아직 없습니다</td></tr>`;
  rowActions("#db-table", rows, (x) => fillGeneric($("#db-form"), x, DEBT_FIELDS), "/api/wealth/liabilities", loadDebt);
}
function rowActions(sel, rows, onEdit, base, reload) {
  $(sel + " tbody").querySelectorAll("button").forEach((b) => b.addEventListener("click", async () => {
    const id = Number(b.closest("tr").dataset.id), x = rows.find((r) => r.id === id);
    if (b.dataset.act === "edit") return onEdit(x);
    if (!window.confirm(`'${x.name || x.apt_name}' 을(를) 삭제할까요?`)) return;
    try { await api(`${base}/${id}`, { method: "DELETE" }); await reload(); } catch (e) { msg(e); }
  }));
}

// ---- 현금흐름 -----------------------------------------------------------------
const FREQ = { M: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], Q1: [1, 4, 7, 10], Q2: [2, 5, 8, 11], Q3: [3, 6, 9, 12], H: [6, 12], Y: [12] };
const CF_FIELDS = ["kind", "name", "symbol", "currency", "amount", "pay_day", "tax_kind", "note"];
function setMonths(ms) {
  $("#cf-months").innerHTML = "지급 월: " + Array.from({ length: 12 }, (_, i) => i + 1)
    .map((m) => `<label class="mchk"><input type="checkbox" value="${m}" ${ms.includes(m) ? "checked" : ""}>${m}월</label>`).join("");
}
function freqOf(ms) {
  const k = Object.keys(FREQ).find((k) => FREQ[k].join() === ms.join());
  return k || "C";
}
function autoTax() {
  const f = $("#cf-form");
  f.tax_kind.value = f.kind.value === "RENT" || f.kind.value === "OTHER" ? "NONE"
    : f.kind.value === "INTEREST" ? "INTEREST" : f.currency.value === "USD" ? "US_DIV" : "KR_DIV";
}
function bindCash() {
  const f = $("#cf-form");
  setMonths(FREQ.Q3); autoTax();
  f.freq.addEventListener("change", () => { if (f.freq.value !== "C") setMonths(FREQ[f.freq.value]); });
  f.kind.addEventListener("change", () => {
    autoTax();
    if (f.kind.value !== "DIVIDEND") { f.freq.value = "M"; setMonths(FREQ.M); }
  });
  f.currency.addEventListener("change", autoTax);
  $("#cf-months").addEventListener("change", () => (f.freq.value = freqOf(pickedMonths())));
  f.name.addEventListener("change", () => {
    const o = [...$("#cf-holdings").options].find((o) => o.value === f.name.value);
    if (o) { f.symbol.value = o.dataset.sym; f.currency.value = o.dataset.cur; autoTax(); }
  });
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = { kind: f.kind.value, name: f.name.value.trim(), symbol: f.symbol.value.trim() || null,
      currency: f.currency.value, amount: clean(f.amount.value), months: pickedMonths(),
      pay_day: Number(clean(f.pay_day.value) || 15), tax_kind: f.tax_kind.value, note: f.note.value.trim() || null };
    try {
      await api("/api/wealth/cashflows" + (f.id.value ? "/" + f.id.value : ""), { method: f.id.value ? "PUT" : "POST", body: JSON.stringify(body) });
      fillGeneric(f, null, CF_FIELDS); f.freq.value = "Q3"; setMonths(FREQ.Q3); autoTax(); await loadCash();
    } catch (e) { msg(e); }
  });
  f.querySelector("[data-cancel]").addEventListener("click", () => { fillGeneric(f, null, CF_FIELDS); setMonths(FREQ.Q3); f.freq.value = "Q3"; autoTax(); });
  document.querySelectorAll("[data-year]").forEach((b) => b.addEventListener("click", () => { W.year += Number(b.dataset.year); loadCash(); }));
}
const pickedMonths = () => [...$("#cf-months").querySelectorAll("input:checked")].map((x) => Number(x.value));
async function loadCash() {
  const [cal, items] = await Promise.all([api("/api/wealth/calendar?year=" + W.year), api("/api/wealth/cashflows")]);
  if (state.view) {
    $("#cf-holdings").innerHTML = state.view.positions.filter((p) => p.asset_class.startsWith("STOCK"))
      .map((p) => `<option value="${esc(p.name)}" data-sym="${esc(p.symbol)}" data-cur="${p.currency}">${esc(p.symbol)}</option>`).join("");
  }
  $("#cf-year").textContent = cal.year + "년";
  $("#cf-net").textContent = won(cal.annual_net_krw);
  $("#cf-gross").textContent = `세전 ${won(cal.annual_gross_krw)}` + (cal.missing_fx ? " · 환율이 없어 달러 수입은 0원" : "");
  $("#cf-avg").textContent = won(cal.monthly_avg_net_krw);
  $("#cf-tax").textContent = won(cal.annual_tax_krw);
  $("#cf-debt").textContent = won(cal.annual_debt_payment_krw);
  barChart($("#cf-bars"), cal.months.map((m) => ({
    label: m.month + "월", value: Number(m.income_net_krw),
    tip: `<b>${cal.year}년 ${m.month}월</b><div>수입(세후) <b>${won(m.income_net_krw)}</b></div><div class="muted">세전 ${won(m.income_gross_krw)} · 상환 ${won(m.debt_payment_krw)}</div>`,
  })), { label: "월별 세후 수입", height: 200, single: "b-in" });
  const today = new Date();
  $("#cf-cal").innerHTML = cal.months.map((m) => `<div class="calm ${cal.year === today.getFullYear() && m.month === today.getMonth() + 1 ? "now" : ""}">
    <div class="calh"><b>${m.month}월</b><span class="${Number(m.income_net_krw) ? "pos" : "muted"}">${Number(m.income_net_krw) ? "+" + eok(m.income_net_krw) : "-"}</span></div>
    ${m.events.map((e) => `<div class="cale ${e.flow}" title="${esc(e.name)} ${won(e.net_krw)}"><span class="d">${e.day}일</span><span class="n">${esc(e.name)}</span><span class="v">${e.flow === "in" ? "+" : ""}${eok(e.net_krw)}</span></div>`).join("")}
  </div>`).join("");
  const lab = Object.fromEntries(W.meta.cashflow_kinds.map((k) => [k.key, k.label]));
  const tlab = Object.fromEntries(W.meta.tax_kinds.map((k) => [k.key, k.label]));
  const fx = Number(cal.usd_krw || 0);
  $("#cf-table tbody").innerHTML = items.map((c) => `<tr data-id="${c.id}">
    <td>${esc(lab[c.kind])}</td><td>${esc(c.name)}${c.symbol ? `<span class="sym">${esc(c.symbol)}</span>` : ""}</td>
    <td class="num">${c.currency === "USD" ? "$" + num(c.amount) : won(c.amount)}</td><td>${c.months.length === 12 ? "매월" : c.months.join("·") + "월"} ${c.pay_day}일</td>
    <td class="num">${krw(Number(c.amount) * c.months.length * (c.currency === "USD" ? fx : 1))}</td><td class="muted">${esc(tlab[c.tax_kind])}</td>
    <td class="num"><button type="button" class="link" data-act="edit">수정</button><button type="button" class="link danger" data-act="del">삭제</button></td></tr>`).join("")
    || `<tr><td colspan="7" class="muted center">아직 없습니다</td></tr>`;
  rowActions("#cf-table", items, (c) => { const f = $("#cf-form"); fillGeneric(f, c, CF_FIELDS); setMonths(c.months); f.freq.value = freqOf(c.months); },
    "/api/wealth/cashflows", loadCash);
}

// ---- 세금 --------------------------------------------------------------------
function bindTax() {
  $("#tx-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    try {
      renderTax(await api("/api/wealth/tax/inputs", { method: "PUT", body: JSON.stringify({
        realized_ytd: clean(f.realized_ytd.value) || "0", other_fin_income: clean(f.other_fin_income.value) || "0" }) }));
    } catch (e) { msg(e); }
  });
}
async function loadTax() { renderTax(await api("/api/wealth/tax")); }
function renderTax(t) {
  const f = $("#tx-form"), o = t.overseas, d = t.dividend;
  f.realized_ytd.value = Number(t.inputs.realized_ytd) || "";
  f.other_fin_income.value = Number(t.inputs.other_fin_income) || "";
  $("#tx-year").textContent = t.year + "년 기준";
  const kv = (rows) => rows.map(([k, v, cls]) => `<div><span class="muted">${k}</span><b class="${cls || ""}">${v}</b></div>`).join("");
  $("#tx-overseas").innerHTML = kv([
    ["올해 실현 손익", signed(o.realized_ytd_krw, krw) + "원", tone(o.realized_ytd_krw)],
    ["지금까지 낼 세금", won(o.tax_on_realized_krw)],
    ["미국 주식 평가손익 (미실현)", signed(o.unrealized_krw, krw) + "원", tone(o.unrealized_krw)],
    ["올해 전부 판다면 낼 세금", won(o.tax_if_sell_all_krw)],
  ]);
  const room = Number(o.tax_free_room_krw);
  $("#tx-room").className = room > 0 ? "okbox" : "warn";
  $("#tx-room").innerHTML = room > 0
    ? `올해 안에 이익을 <b>${won(room)}</b> 더 실현해도 세금이 없습니다 (연 250만원 공제). 오른 종목을 일부 팔았다 다시 사면 매수 단가를 높여 내년 이후 세금을 줄일 수 있어요.`
      + (Number(o.unrealized_loss_krw) < 0 ? ` 손실 중인 종목(${won(-Number(o.unrealized_loss_krw))})을 팔면 이익과 상계됩니다.` : "")
    : `공제 한도 250만원을 넘었습니다. 손실 중인 종목을 연내 매도하면 과세 이익을 줄일 수 있어요` + (Number(o.unrealized_loss_krw) < 0 ? ` (현재 미실현 손실 ${won(-Number(o.unrealized_loss_krw))}).` : ".");
  $("#tx-pos tbody").innerHTML = o.positions.map((p) => `<tr><td>${esc(p.name)}<span class="sym">${esc(p.symbol)}</span></td>
    <td class="num">${krw(p.value_krw)}</td><td class="num ${tone(p.pl_krw)}">${signed(p.pl_krw, krw)}</td></tr>`).join("")
    || `<tr><td colspan="3" class="muted center">미국 주식이 없거나 원금 정보가 없습니다</td></tr>`;
  $("#tx-div").innerHTML = kv([
    ["국내 배당 (세전)", won(d.kr_dividend_krw)], ["미국 배당 (세전)", won(d.us_dividend_krw)],
    ["이자 (세전)", won(Number(d.interest_krw) + Number(d.other_fin_income_krw))],
    ["원천징수 추정", won(d.withheld_krw)],
    ["금융소득 합계", won(d.financial_income_krw), d.comprehensive ? "down" : ""],
  ]);
  const ratio = Math.min(1, Number(d.financial_income_krw) / Number(d.threshold_krw));
  $("#tx-gauge").style.width = ratio * 100 + "%";
  $("#tx-gauge").className = d.comprehensive ? "over" : "";
  $("#tx-div-note").textContent = d.comprehensive
    ? `연 2,000만원을 ${won(d.excess_krw)} 넘어 금융소득 종합과세 대상이 될 수 있습니다. 넘는 금액은 다른 소득과 합쳐 누진세율로 다시 계산되니, 다음 해 5월 종합소득세 신고를 준비하세요.`
    : `금융소득이 연 2,000만원 이하이면 원천징수로 끝납니다 (분리과세). 기준까지 ${won(Number(d.threshold_krw) - Number(d.financial_income_krw))} 남았습니다.`
      + (Number(d.no_withholding_krw) ? ` 월세 등 원천징수 없는 수입 ${won(d.no_withholding_krw)} 은 주택 수와 금액에 따라 따로 신고할 수 있어 여기서는 뺐습니다.` : "");
}

// ---- 부동산 시세 ----------------------------------------------------------------
function bindRe() {
  $("#re-key").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const v = ev.target.molit_service_key.value.trim();
    if (!v) return;
    try { await api("/api/settings", { method: "PUT", body: JSON.stringify({ molit_service_key: v }) }); ev.target.reset(); await loadRe(); $("#re-test").click(); }
    catch (e) { msg(e); }
  });
  $("#re-key-clear").addEventListener("click", async () => {
    if (!window.confirm("서비스키를 지울까요?")) return;
    try { await api("/api/settings", { method: "PUT", body: JSON.stringify({ molit_service_key: "" }) }); await loadRe(); } catch (e) { msg(e); }
  });
  $("#re-test").addEventListener("click", async (ev) => {
    const ul = $("#re-steps"); ev.target.disabled = true; ul.innerHTML = `<li class="muted">테스트 중…</li>`;
    try {
      const r = await api("/api/wealth/realestate/test", { method: "POST" });
      ul.innerHTML = r.steps.map((s) => `<li class="${s.ok ? "ok" : "bad"}"><b>${esc(s.step)}</b> · ${esc(s.detail)}</li>`).join("");
    } catch (e) { ul.innerHTML = `<li class="bad">${esc(e.message)}</li>`; } finally { ev.target.disabled = false; }
  });
  $("#re-update-all").addEventListener("click", () => reUpdate(null, $("#re-update-all")));
  $("#re-find").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const q = ev.target.region.value.trim();
    const hit = W.regions.find((r) => r.name === q || r.code === q) || W.regions.find((r) => r.name.endsWith(q)) || W.regions.find((r) => r.name.includes(q));
    if (!hit) return msg(new Error("시군구를 찾지 못했습니다. 목록에서 골라 주세요."));
    ev.target.region.value = hit.name;
    $("#re-link").lawd_cd.value = hit.code;
    const btn = ev.target.querySelector("button"); btn.disabled = true; btn.textContent = "불러오는 중…";
    try {
      W.complexes = await api("/api/wealth/realestate/complexes?lawd_cd=" + hit.code);
      $("#re-complex-wrap").hidden = false; $("#re-filter").value = ""; renderComplexes();
    } catch (e) { msg(e); } finally { btn.disabled = false; btn.textContent = "단지 불러오기"; }
  });
  $("#re-filter").addEventListener("input", renderComplexes);
  $("#re-preview").addEventListener("click", async () => {
    const out = $("#re-preview-out"); out.innerHTML = `<div class="muted">찾는 중…</div>`;
    try {
      const body = linkBody(); delete body.manual_id;
      const r = await api("/api/wealth/realestate/preview", { method: "POST", body: JSON.stringify(body) });
      out.innerHTML = r.deals.length ? `<div class="okbox">추정 시세 <b>${won(r.estimate_krw)}</b> · 지분 반영 <b>${won(r.value_krw)}</b> (최근 ${Math.min(r.deals.length, body.sample)}건 중앙값)</div>
        <div class="table-wrap"><table class="plain"><thead><tr><th>거래일</th><th>단지</th><th>법정동</th><th class="num">전용</th><th class="num">층</th><th class="num">거래가</th></tr></thead><tbody>
        ${r.deals.map((d) => `<tr><td>${d.date}</td><td>${esc(d.apt_name)}</td><td>${esc(d.umd_nm)}</td><td class="num">${d.area}㎡</td><td class="num">${esc(d.floor)}</td><td class="num">${won(d.price)}</td></tr>`).join("")}</tbody></table></div>`
        : `<div class="warn">조건에 맞는 거래가 없습니다. 단지 이름을 짧게 하거나 기간·면적 범위를 넓혀 보세요.</div>`;
    } catch (e) { out.innerHTML = `<div class="error">${esc(e.message)}</div>`; }
  });
  $("#re-link").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const l = await api("/api/wealth/realestate/links", { method: "POST", body: JSON.stringify(linkBody()) });
      $("#re-preview-out").innerHTML = "";
      await reUpdate([l.id]);
    } catch (e) { msg(e); }
  });
}
function linkBody() {
  const f = $("#re-link");
  return { manual_id: Number(f.manual_id.value), lawd_cd: f.lawd_cd.value.trim(), apt_name: f.apt_name.value.trim(),
    umd_nm: f.umd_nm.value.trim() || null, area: clean(f.area.value), area_tol: clean(f.area_tol.value) || "3",
    share: clean(f.share.value) || "1", months: Number(clean(f.months.value) || 6), sample: Number(clean(f.sample.value) || 3) };
}
function renderComplexes() {
  const q = $("#re-filter").value.trim();
  const rows = W.complexes.filter((c) => !q || c.apt_name.includes(q) || c.umd_nm.includes(q)).slice(0, 300);
  $("#re-complex tbody").innerHTML = rows.map((c, i) => `<tr><td>${esc(c.umd_nm)}</td><td>${esc(c.apt_name)}</td><td class="num">${c.area}㎡</td>
    <td class="num">${c.count}</td><td class="num">${won(c.last_price)}</td><td>${c.last_date}</td>
    <td><button type="button" class="link" data-i="${W.complexes.indexOf(c)}">선택</button></td></tr>`).join("")
    || `<tr><td colspan="7" class="muted center">최근 3개월 거래가 없습니다</td></tr>`;
  $("#re-complex tbody").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    const c = W.complexes[Number(b.dataset.i)], f = $("#re-link");
    f.apt_name.value = c.apt_name; f.umd_nm.value = c.umd_nm; f.area.value = c.area;
    f.scrollIntoView({ behavior: "smooth", block: "center" });
    $("#re-preview").click();
  }));
}
async function reUpdate(ids, btn) {
  if (btn) { btn.disabled = true; btn.textContent = "갱신 중…"; }
  try {
    const r = await api("/api/wealth/realestate/update", { method: "POST", body: JSON.stringify({ ids }) });
    const bad = r.results.filter((x) => !x.ok);
    if (bad.length) msg(new Error(bad.map((x) => x.error).join(" / ")));
    await loadRe(); reloadAll();
  } catch (e) { msg(e); } finally { if (btn) { btn.disabled = false; btn.textContent = "지금 모두 갱신"; } }
}
async function loadRe() {
  const [info, manual] = await Promise.all([api("/api/wealth/realestate/links"), api("/api/manual-assets")]);
  if (!W.regions.length) {
    W.regions = await api("/api/wealth/realestate/regions");
    $("#re-regions").innerHTML = W.regions.map((r) => `<option value="${esc(r.name)}">${r.code}</option>`).join("");
  }
  const ks = $("#re-key-state");
  ks.textContent = info.mock ? "모의 모드: 키 없이 예시 거래로 동작" : info.key_set ? "● 키 저장됨" : "키 없음";
  ks.className = "conn" + (info.key_set || info.mock ? " on" : "");
  $("#re-last").textContent = info.last_run ? `마지막 갱신 ${new Date(info.last_run).toLocaleString("ko-KR")} · ${info.every_days}일마다 자동` : `${info.every_days}일마다 자동 갱신`;
  const res = manual.filter((a) => a.asset_class === "REAL_ESTATE");
  const sel = $("#re-link").manual_id, keep = sel.value;
  sel.innerHTML = res.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("") || `<option value="">부동산 자산 없음</option>`;
  if (keep) sel.value = keep;
  $("#re-links tbody").innerHTML = info.links.map((l) => `<tr data-id="${l.id}">
    <td>${esc(l.asset_name || "(삭제된 자산)")}</td><td>${esc(l.apt_name)}<span class="sym">${esc(l.umd_nm || "")} ${esc(l.region)}</span></td>
    <td class="num">${Number(l.area)}㎡ ±${Number(l.area_tol)}</td><td class="num">${Number(l.share)}</td>
    <td class="num">${l.last_price ? won(l.last_price) : "-"}</td><td class="num">${l.asset_value != null ? won(l.asset_value) : "-"}</td>
    <td>${l.last_error ? `<span class="down">${esc(l.last_error)}</span>` : l.last_deal_date ? `${l.last_deal_date} · ${l.last_deals}건` : '<span class="muted">아직 갱신 전</span>'}
      ${l.last_checked ? `<div class="muted">확인 ${new Date(l.last_checked).toLocaleString("ko-KR")}</div>` : ""}</td>
    <td class="num"><button type="button" class="link" data-act="upd">지금 갱신</button><button type="button" class="link" data-act="edit">조건 수정</button><button type="button" class="link danger" data-act="del">해제</button></td></tr>`).join("")
    || `<tr><td colspan="8" class="muted center">연동된 부동산이 없습니다. 아래에서 연동하세요.</td></tr>`;
  $("#re-links tbody").querySelectorAll("button").forEach((b) => b.addEventListener("click", async () => {
    const id = Number(b.closest("tr").dataset.id), l = info.links.find((x) => x.id === id);
    if (b.dataset.act === "upd") return reUpdate([id], null);
    if (b.dataset.act === "edit") {
      const f = $("#re-link");
      for (const k of ["manual_id", "lawd_cd", "apt_name", "umd_nm", "area", "area_tol", "share", "months", "sample"]) f[k].value = l[k] == null ? "" : (typeof l[k] === "number" ? Number(l[k]) : l[k]);
      return f.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    if (!window.confirm(`'${l.apt_name}' 연동을 해제할까요? 자산과 평가금액은 그대로 남습니다.`)) return;
    try { await api("/api/wealth/realestate/links/" + id, { method: "DELETE" }); await loadRe(); } catch (e) { msg(e); }
  }));
}

wealthBoot().catch(showError);
