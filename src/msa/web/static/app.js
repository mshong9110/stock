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
  const donut = $("#class-donut");
  if (donut && window.MSChart) {
    const total = v.by_class.reduce((a, b) => a + Number(b.value_krw), 0);
    MSChart.mount(donut, (t) => ({
      ...MSChart.base(t),
      tooltip: { ...MSChart.base(t).tooltip, trigger: "item",
        formatter: (p) => `<i class="sw" style="background:${p.color}"></i><b>${esc(p.name)}</b><div style="margin-top:4px">${krw(p.value)}원 · ${pct(p.value / (total || 1))}</div>` },
      title: { text: total >= 1e8 ? (total / 1e8).toFixed(2) + "억" : krw(total), subtext: "총자산", left: "center", top: "39%",
        textStyle: { color: t.ink, fontSize: 20, fontWeight: 700, fontFamily: MSChart.font },
        subtextStyle: { color: t.muted, fontSize: 12, fontFamily: MSChart.font }, itemGap: 4 },
      series: [{ type: "pie", radius: ["64%", "88%"], padAngle: 1.5, avoidLabelOverlap: true, label: { show: false },
        itemStyle: { borderRadius: 4, borderColor: t.card, borderWidth: 2 },
        emphasis: { scale: true, scaleSize: 5 },
        data: v.by_class.map((b) => ({ name: b.label, value: Number(b.value_krw), itemStyle: { color: MSChart.resolve(color(b.key)) } })) }],
    }));
  }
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
    .join("") || `<tr><td colspan="8" class="muted" style="text-align:center">자산이 없습니다. 아래에서 직접 입력하거나 연동 설정에서 키를 넣어 주세요.</td></tr>`;
  document.querySelectorAll("#positions th").forEach((th) => {
    th.classList.toggle("sorted", th.dataset.sort === state.sort);
    th.classList.toggle("asc", th.dataset.sort === state.sort && state.asc);
  });
}

function renderHistory(rows) {
  const el = $("#history");
  heroSpark(rows.map((r) => r.total_value_krw));
  if (rows.length < 2) {
    MSChart.unmount(el);
    el.innerHTML = `<div class="empty">스냅샷이 ${rows.length}일치 쌓였습니다. 이틀 이상 쌓이면 추이가 그려집니다.</div>`;
    return;
  }
  const fmtAxis = (v) => (v >= 1e8 ? (v / 1e8).toFixed(2) + "억" : Math.round(v / 1e4).toLocaleString("ko-KR") + "만");
  el.setAttribute("role", "img"); el.setAttribute("aria-label", "총자산과 투자원금 추이");
  MSChart.mount(el, (t) => ({
    ...MSChart.base(t),
    grid: { left: 8, right: 16, top: 40, bottom: 8, containLabel: true },
    legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 14, itemHeight: 4, itemGap: 20,
      textStyle: { color: t.ink, fontSize: 12, fontFamily: MSChart.font } },
    tooltip: { ...MSChart.base(t).tooltip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: t.faint, type: [4, 4] } },
      formatter: (ps) => `<b>${rows[ps[0].dataIndex].day}</b>` + ps.map((p) =>
        `<div style="margin-top:4px"><i class="sw" style="background:${p.color}"></i>${esc(p.seriesName)} <b>${krw(p.value)}원</b></div>`).join("") },
    xAxis: { type: "category", boundaryGap: false, data: rows.map((r) => r.day.slice(5).replace("-", ".")),
      ...MSChart.axisCommon(t), splitLine: { show: false } },
    yAxis: { type: "value", scale: true, ...MSChart.axisCommon(t), axisLabel: { ...MSChart.axisCommon(t).axisLabel, formatter: fmtAxis } },
    series: [
      { name: "총자산", type: "line", data: rows.map((r) => r.total_value_krw), showSymbol: false, smooth: 0.25,
        lineStyle: { width: 2, color: t.accent }, itemStyle: { color: t.accent }, areaStyle: { color: MSChart.gradient(t.accent, 0.32, 0) } },
      { name: "투자원금", type: "line", data: rows.map((r) => r.total_cost_krw), showSymbol: false,
        lineStyle: { width: 1.5, color: t.muted, type: [5, 4] }, itemStyle: { color: t.muted } },
    ],
  }));
}

// 총자산 카드 오른쪽의 작은 추이 그래프 (최근 90일)
function heroSpark(vals) {
  const el = $("#hero-spark");
  if (!el) return;
  vals = vals.slice(-90);
  if (vals.length < 2) { el.innerHTML = ""; return; }
  const w = 320, h = 96;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (hi === lo) { hi += 1; lo -= 1; }
  const pts = vals.map((v, i) => [(i / (vals.length - 1)) * w, 6 + (1 - (v - lo) / (hi - lo)) * (h - 12)]);
  const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join("");
  const [lx, ly] = pts[pts.length - 1];
  el.innerHTML = `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
    <defs><linearGradient id="hero-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--accent)" stop-opacity=".35"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0"/></linearGradient></defs>
    <path d="${d}L${w} ${h}L0 ${h}Z" fill="url(#hero-fill)"/>
    <path d="${d}" fill="none" stroke="var(--accent)" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>
    <circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3.5" fill="var(--accent)"/></svg>
    <span class="muted">최근 ${vals.length}일</span>`;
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

async function boot() {
  await loadStatus();
  $("#onboard").hidden = state.status.configured;
  fillForm(null);
  await Promise.all([loadManual(), load()]);
}
boot().catch(showError);
setInterval(() => { if (!document.hidden) load(); }, 60_000);

// ---- 화면 전환 ----
function showView(v) {
  document.querySelectorAll("main[id^=view-]").forEach((m) => (m.hidden = m.id !== "view-" + v));
  document.querySelectorAll(".tabs button").forEach((b) => {
    b.classList.toggle("on", b.dataset.view === v);
    if (!b.title) b.title = b.textContent.replace("✦", "").trim(); // 좁은 화면(아이콘만 보일 때) 이름 표시
    if (b.dataset.view === v && $("#page-title")) $("#page-title").textContent = b.title;
  });
  if (v === "settings") loadSettings().catch(showSettingsError);
  if (v === "market") loadMarket();
  if (v === "signals") loadSignals();
  if (location.hash !== "#" + v) history.replaceState(null, "", "#" + v);
  document.dispatchEvent(new CustomEvent("msa:view", { detail: v })); // 다른 화면 모듈(wealth.js 등)이 듣습니다
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));
document.querySelectorAll("[data-goto]").forEach((b) => b.addEventListener("click", () => showView(b.dataset.goto)));

// ---- 시세 조회 ----
$("#quote-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const q = ev.target.q.value.trim();
  if (!q) return;
  const box = $("#quote-result");
  box.innerHTML = `<div class="muted">조회 중…</div>`;
  try {
    const rows = await api("/api/quotes?symbols=" + encodeURIComponent(q));
    box.innerHTML = rows.map((r) => `<div class="quote">
      <div class="sym">${esc(r.symbol)}</div>
      ${r.error ? `<div class="down">${esc(r.error)}</div>` :
        `<div class="px">${r.currency === "USD" ? "$" + Number(r.price).toLocaleString("en-US", { minimumFractionDigits: 2 }) : num(r.price, Number(r.price) < 100 ? 4 : 0) + "원"}</div>
         ${r.change_rate != null ? `<div class="${tone(r.change_rate)}">${signed(r.change_rate, pct)}</div>` : ""}`}
      <div class="src">${esc(r.source || "")}</div></div>`).join("");
  } catch (e) { box.innerHTML = `<div class="down">${esc(e.message)}</div>`; }
});

// ---- 연동 설정 ----
function showSettingsError(e) { flash(e.message, true); }
function flash(msg, bad = false) {
  const b = $("#settings-msg");
  b.textContent = msg; b.hidden = false;
  b.className = bad ? "error" : "okbox";
  clearTimeout(flash._t); flash._t = setTimeout(() => (b.hidden = true), 6000);
}

function renderSettings(s) {
  $("#set-mock").checked = s.mock;
  const t = $("#set-trading");
  t.textContent = s.trading_enabled ? "켜짐" : "꺼짐";
  t.className = "badge " + (s.trading_enabled ? "live" : "safe");
  const conn = (id, on, extra) => { const el = $(id); el.textContent = on ? "● 키 저장됨" + extra : "키 없음"; el.className = "conn" + (on ? " on" : ""); };
  conn("#conn-toss", s.toss_enabled, s.toss_client_secret.source === "env" ? " (.env)" : "");
  conn("#conn-upbit", s.upbit_enabled, s.upbit_secret_key.source === "env" ? " (.env)" : "");
  const f = (form, name) => document.querySelector(`[data-form=${form}] [name=${name}]`);
  f("toss", "toss_client_id").value = s.toss_client_id.value || "";
  f("toss", "toss_account_seq").value = s.toss_account_seq.value || "";
  f("toss", "toss_client_secret").value = "";
  f("toss", "toss_client_secret").placeholder = s.toss_client_secret.set ? `저장됨 ${s.toss_client_secret.value} (바꿀 때만 입력)` : "Client Secret";
  f("upbit", "upbit_access_key").value = s.upbit_access_key.value || "";
  f("upbit", "upbit_secret_key").value = "";
  f("upbit", "upbit_secret_key").placeholder = s.upbit_secret_key.set ? `저장됨 ${s.upbit_secret_key.value} (바꿀 때만 입력)` : "Secret Key";
  f("common", "usd_krw_fallback").value = s.usd_krw_fallback.value || "";
  conn("#conn-ecos", s.ecos_api_key.set, s.ecos_api_key.source === "env" ? " (.env)" : "");
  f("ecos", "ecos_api_key").value = "";
  f("ecos", "ecos_api_key").placeholder = s.ecos_api_key.set ? `저장됨 ${s.ecos_api_key.value} (바꿀 때만 입력)` : "인증키";
  $("#mk-watch [name=briefing_watchlist]").value = s.briefing_watchlist.value || "";
  $("#storage-path").textContent = "키 저장 위치: " + s.storage_path + " (이 PC 에만 저장되며 외부로 보내지 않습니다)";
}
async function loadSettings() { renderSettings(await api("/api/settings")); }

async function saveSettings(body, msg) {
  const s = await api("/api/settings", { method: "PUT", body: JSON.stringify(body) });
  renderSettings(s);
  flash(msg);
  await loadStatus();
  $("#onboard").hidden = state.status.configured;
  await Promise.all([loadManual(), load(true)]);
}

document.querySelectorAll("[data-form]").forEach((form) =>
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = {};
    for (const el of form.querySelectorAll("input[name]")) {
      const v = el.value.trim();
      if (el.type === "password" && !v) continue; // 비밀 값은 새로 입력했을 때만 보냄
      body[el.name] = v;
    }
    try { await saveSettings(body, "저장했습니다. 연동을 다시 불러왔어요."); } catch (e) { showSettingsError(e); }
  })
);

document.querySelectorAll("[data-clear]").forEach((b) =>
  b.addEventListener("click", async () => {
    const which = b.dataset.clear;
    if (!window.confirm({ toss: "토스증권", upbit: "업비트", ecos: "한국은행 ECOS" }[which] + " 키를 지울까요?")) return;
    const body = {
      toss: { toss_client_id: "", toss_client_secret: "", toss_account_seq: "" },
      upbit: { upbit_access_key: "", upbit_secret_key: "" },
      ecos: { ecos_api_key: "" },
    }[which];
    try { await saveSettings(body, "키를 지웠습니다."); } catch (e) { showSettingsError(e); }
  })
);

document.querySelectorAll("[data-test]").forEach((b) =>
  b.addEventListener("click", async () => {
    const name = b.dataset.test, ul = $("#steps-" + name);
    b.disabled = true; ul.innerHTML = `<li class="muted">테스트 중…</li>`;
    try {
      const r = await api(`/api/connections/${name}/test`, { method: "POST" });
      ul.innerHTML = r.steps.map((s) => `<li class="${s.ok ? "ok" : "bad"}"><b>${esc(s.step)}</b> · ${esc(s.detail)}</li>`).join("");
    } catch (e) { ul.innerHTML = `<li class="bad">${esc(e.message)}</li>`; }
    finally { b.disabled = false; }
  })
);

$("#set-mock").addEventListener("change", async (ev) => {
  try { await saveSettings({ mock: ev.target.checked }, ev.target.checked ? "모의 데이터 모드를 켰습니다." : "실데이터 모드로 전환했습니다."); }
  catch (e) { ev.target.checked = !ev.target.checked; showSettingsError(e); }
});
$("#onboard-mock").addEventListener("click", async () => {
  try { await saveSettings({ mock: true }, "모의 데이터 모드를 켰습니다."); showView("dash"); } catch (e) { showError(e); }
});

$("#btn-ip").addEventListener("click", async () => {
  $("#ip-value").textContent = "확인 중…";
  try { $("#ip-value").textContent = (await api("/api/public-ip")).ip; }
  catch (e) { $("#ip-value").textContent = "확인 실패"; showSettingsError(e); }
});

// ---- 시장 브리핑 ----
const mk = { data: null, loading: false };

function spark(vals, w = 120, h = 32, stroke = "var(--accent)") {
  if (!vals || vals.length < 2) return "";
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (hi === lo) { hi += 1; lo -= 1; }
  const pts = vals.map((v, i) => `${((i / (vals.length - 1)) * w).toFixed(1)},${(2 + (1 - (v - lo) / (hi - lo)) * (h - 4)).toFixed(1)}`).join(" ");
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="${stroke}" stroke-width="1.5"/></svg>`;
}
const fmtInd = (x, v) => x.unit === "원" ? Number(v).toLocaleString("ko-KR", { maximumFractionDigits: 1 }) + "원"
  : x.unit === "$" ? "$" + Number(v).toFixed(2)
  : Number(v).toLocaleString("ko-KR", { minimumFractionDigits: x.unit === "pt" && v > 100 ? 0 : x.digits, maximumFractionDigits: x.unit === "pt" && v > 100 ? 1 : x.digits }) + (x.unit === "pt" ? "" : x.unit);
const fmtChg = (x, c) => c == null ? "" : (c > 0 ? "+" : "") + (x.unit === "%" || x.unit === "%p" ? c.toFixed(x.digits) + "%p" : Number(c).toLocaleString("ko-KR", { maximumFractionDigits: 2 }));
const safeUrl = (u) => (u && /^https?:\/\//.test(u) ? u : null);

function renderMarket(d) {
  $("#mk-asof").textContent = new Date(d.as_of).toLocaleString("ko-KR") + " 기준" + (d.mock ? " · 모의 데이터" : "");
  const notes = [...d.notes, ...d.errors.map((e) => "불러오기 실패 · " + e)];
  $("#mk-notes").hidden = !notes.length;
  $("#mk-notes").innerHTML = notes.map(esc).join("<br>");
  $("#mk-summary").innerHTML = d.summary.map((s) => `<li class="t-${s.tone}">${esc(s.text)}</li>`).join("")
    || `<li class="muted">지표를 불러오지 못해 요약을 만들 수 없습니다.</li>`;

  $("#mk-indicators").innerHTML = d.indicators.map((g) => `<h3 class="mk-group">${esc(g.group)}</h3>
    <div class="ind-grid">${g.items.map((x) => {
      const url = safeUrl(x.source_url);
      return `<div class="ind" title="${esc(x.desc)}">
        <div class="ind-label">${esc(x.label)}</div>
        <div class="ind-val">${fmtInd(x, x.value)}</div>
        <div class="ind-chg ${x.change > 0 ? "up" : x.change < 0 ? "down" : ""}">${x.change == null ? "&nbsp;" : esc(x.change_basis + " " + fmtChg(x, x.change))}</div>
        ${spark(x.spark)}
        <div class="ind-desc">${esc(x.desc)}</div>
        <div class="ind-src">${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(x.source)}</a>` : esc(x.source)} · ${esc(x.as_of)}</div>
      </div>`; }).join("")}</div>`).join("") || `<div class="muted">표시할 지표가 없습니다.</div>`;

  const p = (v) => v == null ? `<span class="muted">-</span>` : `<span class="${tone(v)}">${signed(v, pct)}</span>`;
  const price = (e) => e.currency === "USD" ? "$" + Number(e.price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : num(e.price, e.price < 100 ? 2 : 0) + "원";
  $("#mk-etfs tbody").innerHTML = d.etfs.map((e) => e.error
    ? `<tr><td><b>${esc(e.name)}</b><span class="sym">${esc(e.symbol)}</span></td><td colspan="7" class="muted">${esc(e.error)}</td></tr>`
    : `<tr><td><b>${esc(e.name)}</b><span class="sym">${esc(e.symbol)}</span><span class="src">${esc(e.source)}</span></td>
      <td class="num">${price(e)}</td><td class="num">${p(e.r1m)}</td><td class="num">${p(e.r3m)}</td><td class="num">${p(e.r12m)}</td>
      <td class="num">${p(e.dist_ma)}</td>
      <td>${e.above_ma == null ? `<span class="muted">데이터 부족</span>` : e.above_ma ? `<span class="pill good">상승</span>` : `<span class="pill bad">하락</span>`}</td>
      <td>${spark(e.spark, 110, 26, e.above_ma === false ? "var(--down)" : "var(--up)")}</td></tr>`).join("")
    || `<tr><td colspan="8" class="muted">관심 종목이 없습니다.</td></tr>`;

  const dm = d.dual_momentum;
  $("#mk-dm").hidden = !dm;
  if (dm) $("#mk-dm").innerHTML = `<b>듀얼 모멘텀 이번 달 참고 신호: ${esc(dm.pick_name)} (${esc(dm.pick)})</b>
    <div class="muted">${esc(dm.reason)}. 규칙만 계산해 보여줄 뿐 주문하지 않습니다.</div>`;

  $("#mk-reports").innerHTML = d.reports.map((r) => `<div class="rep">
    <div class="rep-head"><b>${esc(r.label)}</b>${safeUrl(r.url) ? `<a class="muted" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">RSS</a>` : ""}</div>
    ${r.error ? `<div class="muted">불러오지 못했습니다: ${esc(r.error)}</div>` : ""}
    <ul>${r.items.map((it) => `<li>
      ${safeUrl(it.link) ? `<a href="${esc(it.link)}" target="_blank" rel="noopener noreferrer">${esc(it.title)}</a>` : esc(it.title)}
      <span class="muted">${esc(it.date || "")}</span>
      ${it.summary ? `<div class="rep-sum">${esc(it.summary)}</div>` : ""}</li>`).join("")}</ul></div>`).join("");

  $("#mk-links").innerHTML = d.links.map((l) => `<a class="lnk" href="${esc(l.url)}" target="_blank" rel="noopener noreferrer">
    <b>${esc(l.label)}</b><span>${esc(l.org)}</span><span class="muted">${esc(l.note)}</span></a>`).join("");
}

async function loadMarket(force = false) {
  if (mk.loading) return;
  if (mk.data && !force) { renderMarket(mk.data); }
  mk.loading = true;
  const btn = $("#mk-refresh"); btn.disabled = true;
  if (!mk.data || force) $("#mk-summary").innerHTML = `<li class="muted">불러오는 중… (처음에는 10~20초 걸릴 수 있어요)</li>`;
  try {
    mk.data = await api("/api/briefing" + (force ? "?refresh=true" : ""));
    renderMarket(mk.data);
    $("#mk-error").hidden = true;
  } catch (e) {
    $("#mk-error").hidden = false; $("#mk-error").textContent = "오류: " + e.message;
  } finally { mk.loading = false; btn.disabled = false; }
  if (!$("#mk-watch [name=briefing_watchlist]").dataset.loaded) {
    try {
      const s = await api("/api/settings");
      const inp = $("#mk-watch [name=briefing_watchlist]");
      inp.value = s.briefing_watchlist.value || ""; inp.dataset.loaded = "1";
    } catch (_) {}
  }
}
$("#mk-refresh").addEventListener("click", () => loadMarket(true));
async function saveWatch(v) {
  try {
    await api("/api/settings", { method: "PUT", body: JSON.stringify({ briefing_watchlist: v }) });
    await loadMarket(true);
  } catch (e) { $("#mk-error").hidden = false; $("#mk-error").textContent = "오류: " + e.message; }
}
$("#mk-watch").addEventListener("submit", (ev) => { ev.preventDefault(); saveWatch(ev.target.briefing_watchlist.value.trim()); });
$("#mk-watch-reset").addEventListener("click", () => { $("#mk-watch [name=briefing_watchlist]").value = ""; saveWatch(""); });

// ---- 매매 신호 ----
const PRESETS = {
  default: { trend_ma: 200, trend_exit: true, rsi_on: true, rsi_period: 2, rsi_buy: 10, rsi_take_profit: true, rsi_sell: 90, wr_on: false, bb_on: false, macd_on: false, adx_on: false, atr_stop_on: false },
  trend: { trend_ma: 200, trend_exit: true, rsi_on: false, wr_on: false, bb_on: false, macd_on: false, adx_on: false, atr_stop_on: false },
  macd: { trend_ma: 200, trend_exit: true, rsi_on: false, wr_on: false, bb_on: false, macd_on: true, adx_on: true, adx_min: 25, atr_stop_on: true, atr_mult: 3 },
  wr: { trend_ma: 200, trend_exit: true, rsi_on: false, wr_on: true, wr_period: 14, wr_buy: -90, bb_on: false, macd_on: false, atr_stop_on: true, atr_mult: 3 },
};
const sg = { loading: false };

function fillRules(r) {
  const f = $("#sg-rules");
  for (const [k, v] of Object.entries(r)) {
    const el = f.elements[k];
    if (!el) continue;
    if (el.type === "checkbox") el.checked = !!v; else el.value = v;
  }
}
function readRules() {
  const f = $("#sg-rules"), body = {};
  for (const el of f.querySelectorAll("input[name]")) body[el.name] = el.type === "checkbox" ? el.checked : Number(el.value);
  return body;
}

function sigChart(ch, w = 260, h = 70) {
  const xs = ch.close.filter((v) => v != null).concat(ch.ma.filter((v) => v != null));
  if (ch.close.length < 2) return "";
  const lo = Math.min(...xs), hi = Math.max(...xs) || 1, n = ch.close.length;
  const X = (i) => (i / (n - 1)) * w, Y = (v) => 3 + (1 - (v - lo) / (hi - lo || 1)) * (h - 6);
  const path = (arr) => arr.map((v, i) => (v == null ? null : `${X(i).toFixed(1)},${Y(v).toFixed(1)}`)).filter(Boolean).join(" ");
  const marks = ch.marks.map(([i, m]) => `<circle cx="${X(i).toFixed(1)}" cy="${Y(ch.close[i]).toFixed(1)}" r="3.2" fill="${m === "B" ? "var(--up)" : "var(--down)"}"/>`).join("");
  return `<svg class="sgchart" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="최근 가격, 이동평균, 매수·매도 표시">
    <polyline points="${path(ch.ma)}" fill="none" stroke="var(--muted)" stroke-width="1" stroke-dasharray="3 3"/>
    <polyline points="${path(ch.close)}" fill="none" stroke="var(--accent)" stroke-width="1.5"/>${marks}</svg>`;
}

function renderSignals(d) {
  $("#sg-asof").textContent = new Date(d.as_of).toLocaleString("ko-KR") + " 기준" + (d.mock ? " · 모의 데이터" : "");
  fillRules(d.rules);
  const dm = d.dual_momentum;
  $("#sg-dm").hidden = !dm;
  if (dm) $("#sg-dm").innerHTML = `<b>자산배분(듀얼 모멘텀) 이번 달: ${esc(dm.pick_name)} (${esc(dm.pick)})</b><div class="muted">${esc(dm.reason)}</div>`;
  const p = (v) => v == null ? "-" : `<span class="${tone(v)}">${signed(v, pct)}</span>`;
  const n1 = (v, dg = 0) => v == null ? "-" : Number(v).toFixed(dg);
  const order = { buy: 0, sell: 1, hold: 2, wait: 3, off: 4 };
  const rows = d.rows.slice().sort((a, b) => (a.error ? 9 : order[a.tone]) - (b.error ? 9 : order[b.tone]));
  $("#sg-list").innerHTML = rows.map((r) => r.error
    ? `<div class="sg"><div class="sg-head"><b>${esc(r.name || r.symbol)}</b><span class="sym">${esc(r.symbol)}</span></div><div class="muted">${esc(r.error)}</div></div>`
    : `<div class="sg">
      <div class="sg-head"><b>${esc(r.name)}</b><span class="sym">${esc(r.symbol)}</span><span class="sg-badge ${r.tone}">${esc(r.label)}</span></div>
      <div class="sg-body">
        <div class="sg-left">
          ${sigChart(r.chart)}
          <ul class="sg-why">${r.reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        </div>
        <table class="sg-ind">
          <tr><th>RSI(${d.rules.rsi_period})</th><td>${n1(r.snapshot.rsi)}</td><th>Williams %R</th><td>${n1(r.snapshot.williams_r)}</td></tr>
          <tr><th>스토캐스틱 %K</th><td>${n1(r.snapshot.stoch_k)}</td><th>볼린저 %B</th><td>${n1(r.snapshot.bb_pct, 2)}</td></tr>
          <tr><th>MACD 히스토그램</th><td class="${tone(r.snapshot.macd_hist)}">${n1(r.snapshot.macd_hist, 2)}</td><th>ADX</th><td>${n1(r.snapshot.adx)}</td></tr>
          <tr><th>${d.rules.trend_ma}일선 대비</th><td>${r.snapshot.ma ? p(r.snapshot.close / r.snapshot.ma - 1) : "-"}</td><th>ATR 손절선</th><td>${r.snapshot.stop ? num(r.snapshot.stop, 2) : "-"}</td></tr>
        </table>
        <table class="sg-perf">
          <tr><th>최근 ${Math.round(r.perf.days / 21)}개월</th><th>수익률</th><th>최대낙폭</th></tr>
          <tr><td>이 규칙</td><td>${p(r.perf.ret)}</td><td>${p(r.perf.mdd)}</td></tr>
          <tr><td>추세 필터만</td><td>${p(r.perf.trend_ret)}</td><td>${p(r.perf.trend_mdd)}</td></tr>
          <tr><td>단순 보유</td><td>${p(r.perf.bh_ret)}</td><td>${p(r.perf.bh_mdd)}</td></tr>
          <tr><td colspan="3" class="muted">매매 ${r.perf.trades}회${r.perf.win_rate != null ? ` · 승률 ${(r.perf.win_rate * 100).toFixed(0)}%` : ""} · 보유 비중 ${(r.perf.exposure * 100).toFixed(0)}%</td></tr>
        </table>
      </div></div>`).join("") || `<div class="muted">관심 종목이 없습니다.</div>`;
}

async function loadSignals(force = false) {
  if (sg.loading) return;
  sg.loading = true; $("#sg-refresh").disabled = true;
  try {
    renderSignals(await api("/api/signals" + (force ? "?refresh=true" : "")));
    $("#sg-error").hidden = true;
  } catch (e) { $("#sg-error").hidden = false; $("#sg-error").textContent = "오류: " + e.message; }
  finally { sg.loading = false; $("#sg-refresh").disabled = false; }
}
$("#sg-refresh").addEventListener("click", () => loadSignals(true));
$("#sg-rules").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/signals/rules", { method: "PUT", body: JSON.stringify(readRules()) });
    await loadSignals();
  } catch (e) { $("#sg-error").hidden = false; $("#sg-error").textContent = "오류: " + e.message; }
});
document.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => {
  fillRules({ ...readRules(), ...PRESETS[b.dataset.preset] });
  $("#sg-rules").requestSubmit();
}));

// 주소의 #탭 으로 바로 열기 (모든 정의 뒤에 실행)
if (["#settings", "#market", "#signals"].includes(location.hash)) showView(location.hash.slice(1));

// ---- 화면 테마 (기본 어둡게) ----
function applyTheme(th) {
  document.documentElement.dataset.theme = th;
  $("#theme").textContent = th === "dark" ? "밝게" : "어둡게";
  try { localStorage.setItem("msa-theme", th); } catch (_) {}
}
applyTheme(document.documentElement.dataset.theme || "dark");
$("#theme").addEventListener("click", () => applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
