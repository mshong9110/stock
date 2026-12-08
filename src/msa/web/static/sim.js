"use strict";
// 투자 실험 탭: 과거 데이터 백테스트 + 오늘부터 모의투자. 가상 자금 계산만 하며 주문하지 않습니다.
(function () {
  const S = { meta: null, year: 2012, log: true, result: null, timer: null, busy: false,
    group: "all", shown: null, all: false, ai: null, aiBusy: false };
  // 기준(S&P 500 주황, KODEX 200 파랑)과 겹치지 않는 색만
  const PALETTE = ["--c-CRYPTO", "--c-REAL_ESTATE", "--c-OTHER", "--accent", "--muted", "--up"];
  const TABLE_N = 15; // '전체'에서 처음 보여 줄 줄 수
  const TOP_N = 5; // 차트에 처음 보여 줄 상위 전략 수 (기준 2개는 항상)
  // 시장 상황에 따라 종목을 바꾸는 전략 = 자산배분·기준이 아니고, 한 번 사고 끝나지 않는 것
  const isDynamic = (s) => !["bench", "alloc"].includes(s.group) && s.schedule !== "once";
  const groupName = (g) => (S.meta?.groups || {})[g] || g;

  const man = (v) => (v == null ? "-" : `${Math.round(v / 1e4).toLocaleString("ko-KR")}<span class="unit">만 원</span>`);
  const p1 = (v) => (v == null ? "-" : (Number(v) * 100).toFixed(1) + "%");
  const sp = (v) => (v == null ? "-" : `<span class="${tone(v)}">${signed(v, p1)}</span>`);
  const pp = (v) => (v == null ? "-" : `<span class="${tone(v)}">${Number(v) > 0 ? "+" : ""}${(Number(v) * 100).toFixed(1)}%p</span>`);
  const nameOf = (sym) => (S.meta?.assets.find((a) => a.symbol === sym) || {}).name || sym;

  function colorOf(key) {
    if (key === "bh_spy") return "var(--us)";
    if (key === "bh_kospi") return "var(--kr)";
    const shown = S.shown ? [...S.shown].filter((k) => k !== "bh_spy" && k !== "bh_kospi") : [];
    const i = shown.indexOf(key);
    return i < 0 ? "var(--line)" : `var(${PALETTE[i % PALETTE.length]})`;
  }

  function err(e) {
    const b = $("#sim-error");
    b.hidden = !e;
    if (e) b.textContent = "오류: " + e.message;
  }

  // ---- 시작 ----------------------------------------------------------------
  async function boot() {
    S.meta = await api("/api/sim/meta");
    const years = [];
    for (let y = S.meta.max_start_year - 2; y >= S.meta.min_start_year; y--) years.push(y);
    $("#sim-year").innerHTML = years.map((y) => `<option value="${y}" ${y === S.year ? "selected" : ""}>${y}년부터</option>`).join("");
    const by = {};
    S.meta.strategies.forEach((s) => (by[s.group] = by[s.group] || []).push(s));
    $("#sim-paper-pick").innerHTML = Object.keys(S.meta.groups).filter((g) => by[g]).map((g) => `<div class="sim-pick-row">
      <label class="sim-all"><input type="checkbox" data-all="${g}">${esc(groupName(g))}</label>
      <div class="sim-checks">${by[g].map((s) =>
        `<label title="${esc(s.desc)}"><input type="checkbox" name="s" value="${s.key}" ${g === "bench" || g === "ai" ? "checked" : ""}>${esc(s.name)}</label>`).join("")}</div>
    </div>`).join("");
    $("#sim-paper-pick").querySelectorAll("[data-all]").forEach((b) => b.addEventListener("change", () =>
      b.closest(".sim-pick-row").querySelectorAll("input[name=s]").forEach((x) => (x.checked = b.checked))));
  }

  async function open() {
    try {
      if (!S.meta) await boot();
      await checkData(true);
      await loadPaper();
      await loadAi(true);
    } catch (e) { err(e); }
  }

  // ---- 과거 시세 -------------------------------------------------------------
  async function checkData(auto) {
    const d = await api("/api/sim/data");
    renderData(d);
    if (d.update.running) return poll();
    if (auto && (d.stale || !d.ready)) return startUpdate();
    if (d.ready) await runBacktest();
  }
  async function startUpdate() {
    renderData(await api("/api/sim/data/update", { method: "POST" }));
    poll();
  }
  function poll() {
    clearTimeout(S.timer);
    S.timer = setTimeout(async () => {
      try {
        const d = await api("/api/sim/data");
        renderData(d);
        if (d.update.running) return poll();
        if (d.ready) { await runBacktest(); await loadPaper(); }
      } catch (e) { err(e); }
    }, 1500);
  }
  function renderData(d) {
    const u = d.update;
    let txt;
    if (u.running) {
      txt = `과거 시세 받는 중 ${u.done}/${u.total}` + (u.current ? ` · ${esc(nameOf(u.current))}` : "") +
        (d.ready ? "" : " · 처음 한 번은 2분 정도 걸립니다");
    } else if (!d.ready) {
      txt = "과거 시세가 아직 없습니다";
    } else {
      txt = `${d.symbols}개 종목 · ${d.first} ~ ${d.last}` + (d.mock ? " · 모의 데이터" : "");
    }
    const errs = (u.errors || []).map((x) => `<div class="bad">${esc(x)}</div>`).join("");
    $("#sim-data").innerHTML = `<span>${txt}</span>
      <button type="button" id="sim-update" ${u.running ? "disabled" : ""}>${d.ready ? "시세 다시 받기" : "과거 시세 받기"}</button>${errs}`;
    $("#sim-update").addEventListener("click", () => startUpdate().catch(err));
  }

  // ---- 백테스트 ---------------------------------------------------------------
  async function runBacktest() {
    if (S.busy) return;
    S.busy = true;
    try {
      S.result = await api(`/api/sim/backtest?start_year=${S.year}`);
      render();
      err(null);
    } catch (e) { err(e); }
    finally { S.busy = false; }
  }

  function render() {
    const r = S.result;
    const all = r.strategies.slice().sort((a, b) => (b.metrics.cagr ?? -9) - (a.metrics.cagr ?? -9));
    if (!S.shown) S.shown = new Set(["bh_spy", "bh_kospi", ...all.filter((x) => x.group !== "bench").slice(0, TOP_N).map((x) => x.key)]);
    const rows = all.filter((x) => S.group === "all" || x.group === S.group || x.group === "bench");
    renderGroups(r);
    renderChart(r);
    const cut = S.group === "all" && !S.all && rows.length > TABLE_N;
    renderTable(cut ? rows.slice(0, TABLE_N) : rows);
    $("#sim-more").hidden = S.group !== "all" || rows.length <= TABLE_N;
    $("#sim-more").textContent = cut ? `${rows.length}개 모두 보기` : `상위 ${TABLE_N}개만 보기`;
    renderYearly(rows);
    renderPicks(r);
    const late = r.late_listed.map((x) => `${x.name}(${x.since.slice(0, 4)}년 상장)`).join(", ");
    $("#sim-note").textContent =
      `${r.start} ~ ${r.end} · 표의 줄을 누르면 차트에 넣거나 뺍니다. 결정은 그날 종가까지의 정보로 하고 다음 거래일 시가에 체결합니다. ` +
      `매매 비용은 편도로 국내 ${(r.costs.KR * 100).toFixed(3)}%, 미국 ${(r.costs.US * 100).toFixed(2)}%(수수료·환전·슬리피지)를 뺐습니다. ` +
      `미국 ETF는 그날 원/달러 환율로 원화 환산했습니다. 배당·세금·현금 이자는 빠져 있어, 배당이 많은 종목(SCHD 등)은 실제보다 낮게, ` +
      `매매가 잦은 전략은 세금만큼 실제보다 높게 나옵니다. ` +
      `단타·스윙 전략은 일봉 종가로 판단하므로 하루 안에 사고파는 매매는 시험하지 못하며, 쉬는 동안의 현금 이자는 없습니다. ` +
      `레버리지 ETF는 큰 손실 위험이 있습니다. AI 추천은 Claude 가 과거 결과를 이미 알고 있어 백테스트에서 뺐고 모의투자로만 평가합니다. ` +
      (late ? `늦게 상장된 ${late}는 상장 1년 뒤부터 후보가 됩니다. ` : "") +
      `과거 결과는 앞으로의 수익을 보장하지 않습니다.`;
  }

  function renderChart(r) {
    const el = $("#sim-chart");
    MSChart.mount(el, (t) => ({
      ...MSChart.base(t),
      grid: { left: 8, right: 16, top: 56, bottom: 8, containLabel: true },
      legend: { type: "scroll", top: 0, left: 0, right: 0, icon: "roundRect", itemWidth: 14, itemHeight: 4, itemGap: 16,
        textStyle: { color: t.ink, fontSize: 12, fontFamily: MSChart.font }, pageTextStyle: { color: t.muted } },
      tooltip: { ...MSChart.base(t).tooltip, trigger: "axis", order: "valueDesc",
        axisPointer: { type: "line", lineStyle: { color: t.faint, type: [4, 4] } },
        formatter: (ps) => `<b>${ps[0].axisValue}</b>` + ps.slice().sort((a, b) => b.value - a.value).map((p) =>
          `<div style="margin-top:4px"><i class="sw" style="background:${p.color}"></i>${esc(p.seriesName)} <b>${Math.round(p.value / 1e4).toLocaleString("ko-KR")}만</b></div>`).join("") },
      xAxis: { type: "category", boundaryGap: false, data: r.dates, ...MSChart.axisCommon(t), splitLine: { show: false },
        axisLabel: { ...MSChart.axisCommon(t).axisLabel, formatter: (v) => v.slice(0, 4),
          interval: (i, v) => i > 0 && r.dates[i - 1].slice(0, 4) !== v.slice(0, 4) } },
      yAxis: { type: S.log ? "log" : "value", scale: true, logBase: 2, ...MSChart.axisCommon(t),
        min: (e) => (S.log ? e.min * 0.9 : undefined), max: (e) => (S.log ? e.max * 1.05 : undefined),
        axisLabel: { ...MSChart.axisCommon(t).axisLabel, formatter: (v) => Math.round(v / 1e4).toLocaleString("ko-KR") + "만" } },
      series: r.strategies.filter((s) => S.shown.has(s.key)).map((s) => {
        const c = MSChart.resolve(colorOf(s.key)), bench = s.group === "bench";
        return { name: s.name, type: "line", data: s.series, showSymbol: false, smooth: 0.15,
          lineStyle: { width: bench ? 2 : 1.5, color: c, type: bench ? [6, 4] : "solid" }, itemStyle: { color: c },
          emphasis: { focus: "series" } };
      }),
    }));
  }

  function renderTable(rows) {
    const best = rows.find((x) => x.group !== "bench");
    const tb = $("#sim-table tbody");
    tb.innerHTML = rows.map((s) => {
      const m = s.metrics, vs = m.vs || {};
      const isSpy = s.key === "bh_spy", isKr = s.key === "bh_kospi";
      return `<tr data-key="${s.key}" class="${S.shown.has(s.key) ? "on" : ""}">
        <td><span class="sim-sw" style="background:${colorOf(s.key)}"></span><b class="${s === best ? "best" : ""}">${esc(s.name)}</b><span class="sim-tag">${esc(groupName(s.group))}</span>
          <span class="desc">${esc(s.desc)}${s.source ? ` <span class="src">· ${esc(s.source)}</span>` : ""}</span></td>
        <td class="num">${man(m.final)}</td>
        <td class="num">${sp(m.cagr)}</td>
        <td class="num">${isSpy ? "-" : pp(vs.spy?.excess_cagr)}</td>
        <td class="num">${isKr ? "-" : pp(vs.kospi?.excess_cagr)}</td>
        <td class="num"><span class="down">${p1(m.mdd)}</span></td>
        <td class="num">${m.sharpe == null ? "-" : m.sharpe.toFixed(2)}</td>
        <td class="num">${isSpy || vs.spy?.rolling3y_win_rate == null ? "-" : (vs.spy.rolling3y_win_rate * 100).toFixed(0) + "%"}</td>
        <td class="num">${sp(m.cagr_first_half)} · ${sp(m.cagr_second_half)}</td>
        <td class="num">${s.trades.toLocaleString("ko-KR")}회 · ${man(s.costs)} · ${p1(s.exposure)}</td>
      </tr>`;
    }).join("");
    tb.querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => {
      const k = tr.dataset.key;
      if (S.shown.has(k)) S.shown.delete(k); else S.shown.add(k);
      render();
    }));
  }

  function renderYearly(rows) {
    const years = Object.keys(rows[0].metrics.yearly || {});
    $("#sim-yearly thead").innerHTML = `<tr><th>전략</th>${years.map((y) => `<th class="num">${y}</th>`).join("")}</tr>`;
    $("#sim-yearly tbody").innerHTML = rows.map((s) =>
      `<tr><td>${esc(s.name)}</td>${years.map((y) => `<td class="num">${sp(s.metrics.yearly[y])}</td>`).join("")}</tr>`).join("");
  }

  function renderGroups(r) {
    const counts = {};
    r.strategies.forEach((s) => (counts[s.group] = (counts[s.group] || 0) + 1));
    const gs = ["all", ...Object.keys(r.groups).filter((g) => counts[g] && g !== "bench")];
    $("#sim-groups").innerHTML = gs.map((g) => `<button type="button" data-g="${g}" aria-pressed="${S.group === g}">${
      g === "all" ? "전체" : esc(groupName(g))} <span class="unit">${g === "all" ? r.strategies.length : counts[g]}</span></button>`).join("") +
      `<button type="button" id="sim-shown-reset" class="push">차트: 상위 ${TOP_N}개</button>`;
    $("#sim-groups").querySelectorAll("[data-g]").forEach((b) => b.addEventListener("click", () => { S.group = b.dataset.g; render(); }));
    $("#sim-shown-reset").addEventListener("click", () => { S.shown = null; render(); });
  }

  function renderPicks(r) {
    const list = r.strategies.filter((s) => isDynamic(s) && (S.group === "all" || s.group === S.group))
      .sort((a, b) => (b.metrics.cagr ?? -9) - (a.metrics.cagr ?? -9));
    $("#sim-picks").innerHTML = list.map((s) => `<div class="sim-pick">
      <h3><span class="sim-sw" style="background:${colorOf(s.key)}"></span>${esc(s.name)}<span class="sim-tag">${esc(groupName(s.group))}</span></h3>
      <div class="muted">${s.target_date ? esc(s.target_date) + " 종가 기준" : ""} · ${s.pending ? "다음 거래일 시가에 바꿀 예정" : "지금 이 비중으로 보유"}</div>
      <ul>${s.target.length ? s.target.map((t) => `<li><span>${esc(t.name)} <span class="sym">${esc(t.symbol)}</span></span><span class="w">${p1(t.weight)}</span></li>`).join("")
        : `<li class="muted">전부 현금</li>`}</ul>
    </div>`).join("");
  }

  // ---- 모의투자 ---------------------------------------------------------------
  async function loadPaper() {
    const d = await api("/api/sim/paper");
    const box = $("#sim-paper");
    if (!d.accounts.length) {
      box.innerHTML = `<div class="sim-empty">아직 시작한 모의투자가 없습니다. 위에서 전략을 고르고 '오늘부터 시작'을 누르세요.</div>`;
      return;
    }
    box.innerHTML = d.accounts.map((a) => {
      const head = `<div class="sim-acct-head"><b>${esc(a.name)}</b><span class="muted">${esc(a.start)} 시작${a.days ? ` · ${a.days}거래일` : ""}</span>
        <button type="button" class="push sim-del" data-id="${a.id}">삭제</button></div>`;
      if (!["running", "started"].includes(a.status)) return `<div class="sim-acct">${head}<div class="muted sim-wait">${esc(a.note || "")}</div></div>`;
      const hold = (a.weights.length ? a.weights : a.target);
      return `<div class="sim-acct">${head}
        ${a.series.length > 1 ? spark(a.series, 260, 40) : ""}
        <dl class="sim-kv">
          <dt>평가금액</dt><dd>${man(a.value)} ${sp(a.return)}</dd>
          <dt>같은 기간 S&amp;P 500</dt><dd>${sp(a.spy_return)}</dd>
          <dt>같은 기간 KODEX 200</dt><dd>${sp(a.kospi_return)}</dd>
        </dl>
        <div class="sim-hold">${a.weights.length ? "보유" : "다음 거래일 매수 예정"}: ${hold.map((t) => `${esc(t.name)} ${p1(t.weight)}`).join(" · ") || "현금"}</div>
        ${a.outdated ? `<div class="muted sim-wait">이 전략의 규칙이 시작 후 바뀌었습니다. 지금 결과는 새 규칙으로 다시 계산한 값입니다.</div>` : ""}
      </div>`;
    }).join("");
    box.querySelectorAll(".sim-del").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm("이 모의투자를 삭제할까요?")) return;
      try { await api(`/api/sim/paper/${b.dataset.id}`, { method: "DELETE" }); await loadPaper(); } catch (e) { err(e); }
    }));
  }

  // ---- AI 추천 ------------------------------------------------------------------
  async function loadAi(auto) {
    S.ai = await api("/api/sim/ai");
    renderAi();
    // AI 모의투자가 있고 이번 달 판단이 아직 없으면 자동으로 받습니다 (키가 있을 때만)
    if (auto && S.ai.due && S.ai.has_key && !S.aiBusy) await aiDecide(false);
  }
  async function aiDecide(force) {
    S.aiBusy = true;
    renderAi();
    try {
      await api(`/api/sim/ai/decide${force ? "?force=true" : ""}`, { method: "POST" });
      S.ai = await api("/api/sim/ai");
      await loadPaper();
      err(null);
    } catch (e) { err(e); }
    finally { S.aiBusy = false; renderAi(); }
  }
  function renderAi() {
    const a = S.ai, box = $("#sim-ai"), btn = $("#sim-ai-run");
    if (!a) return;
    btn.disabled = S.aiBusy || !a.has_key;
    btn.textContent = S.aiBusy ? "Claude 가 판단하는 중…" : "지금 판단 받기";
    let head = "";
    if (!a.has_key) head = `<div class="sim-empty">Claude API 키가 필요합니다. 연동 설정에서 Anthropic API 키를 넣으면 쓸 수 있습니다.</div>`;
    else if (!a.decisions.length) head = `<div class="sim-empty">아직 판단이 없습니다. 아래 모의투자에서 'AI 추천 (Claude)'로 시작하면 이번 달 판단을 받아 옵니다. 한 번에 몇백 원 정도의 API 요금이 듭니다.</div>`;
    box.innerHTML = head + a.decisions.slice(0, 6).map((d, i) => `<details class="sim-ai-d" ${i === 0 ? "open" : ""}>
      <summary><b>${esc(d.date)}</b> 종가 기준 <span class="muted">· ${d.picks.map((x) => `${esc(x.name)} ${p1(x.weight)}`).join(" · ") || "전부 현금"}</span></summary>
      <p>${esc(d.summary)}</p>
      <ul>${d.picks.map((x) => `<li><b>${esc(x.name)}</b> <span class="sym">${esc(x.symbol)}</span> <span class="w">${p1(x.weight)}</span><div class="muted">${esc(x.reason)}</div></li>`).join("")}</ul>
      <div class="muted sim-ai-m">${esc(d.model)} · ${esc(d.created_at)}</div>
    </details>`).join("");
  }
  $("#sim-ai-run").addEventListener("click", () => {
    if (confirm("Claude 에게 지금 시점의 판단을 새로 받을까요? API 요금이 듭니다.")) aiDecide(true);
  });

  $("#sim-paper-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const keys = [...ev.target.querySelectorAll("input[name=s]:checked")].map((x) => x.value);
    try {
      await api("/api/sim/paper", { method: "POST", body: JSON.stringify({ strategies: keys }) });
      await loadPaper();
      if (keys.includes("ai_claude")) await loadAi(true);
      err(null);
    } catch (e) { err(e); }
  });
  $("#sim-more").addEventListener("click", () => { S.all = !S.all; render(); });
  $("#sim-year").addEventListener("change", (ev) => { S.year = Number(ev.target.value); runBacktest(); });
  $("#sim-log").addEventListener("click", (ev) => {
    S.log = !S.log;
    ev.target.setAttribute("aria-pressed", String(S.log));
    if (S.result) renderChart(S.result);
  });

  document.addEventListener("msa:view", (ev) => { if (ev.detail === "sim") open(); });
  $("#refresh").addEventListener("click", () => {
    if ((document.querySelector(".tabs button.on") || {}).dataset?.view === "sim") open();
  });
  if (location.hash === "#sim") showView("sim");
})();
