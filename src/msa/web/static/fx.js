"use strict";
// 투자 실험 탭 · 수식 전략 최적화 실험. 가상 자금 계산만 하며 주문하지 않습니다.
(function () {
  const S = { data: null, sel: null, timer: null };
  const p1 = (v) => (v == null ? "-" : (Number(v) * 100).toFixed(1) + "%");
  const sp = (v) => (v == null ? "-" : `<span class="${tone(v)}">${signed(v, p1)}</span>`);
  const pp = (v) => (v == null ? "-" : `<span class="${tone(v)}">${Number(v) > 0 ? "+" : ""}${(Number(v) * 100).toFixed(1)}%p</span>`);
  const man = (v) => (v == null ? "-" : `${Math.round(v / 1e4).toLocaleString("ko-KR")}<span class="unit">만 원</span>`);
  const onSim = () => (document.querySelector(".tabs button.on") || {}).dataset?.view === "sim";
  const med = (xs) => { const a = xs.filter((x) => x != null).sort((x, y) => x - y); return a.length ? a[Math.floor((a.length - 1) / 2)] : null; };

  function err(e) {
    const b = $("#sim-error");
    b.hidden = !e;
    if (e) b.textContent = "오류: " + e.message;
  }

  async function load(auto) {
    let d;
    try { d = await api("/api/sim/formula"); } catch (e) {
      $("#fx-status").innerHTML = `<span>${esc(e.message)}</span>`;
      if (onSim()) S.timer = setTimeout(() => load(auto), 3000); // 과거 시세를 받는 중이면 끝난 뒤 이어서
      return;
    }
    S.data = d.ready ? d : S.data;
    renderStatus(d);
    if (d.status.running) return poll();
    if (!d.ready && auto && !d.status.error) return startFit();
    if (d.ready) render();
  }
  async function startFit() {
    try {
      const r = await api("/api/sim/formula/fit", { method: "POST" });
      renderStatus({ ready: !!S.data, status: r.status });
      poll();
    } catch (e) { err(e); }
  }
  function poll() {
    clearTimeout(S.timer);
    if (onSim()) S.timer = setTimeout(() => load(false), 1500);
  }
  function renderStatus(d) {
    const st = d.status;
    let t;
    if (st.running) t = `계수 맞추는 중 ${st.done}/${st.total} · 전략 50개 × 연도별로 약 1분 걸립니다`;
    else if (st.error) t = `계수 맞추기 실패: ${esc(st.error)}`;
    else if (!d.ready) t = "아직 계수를 맞추지 않았습니다";
    else t = `${d.start} ~ ${d.end} · 학습은 ${d.train_start.slice(0, 7)}부터 · 계수 맞춘 시각 ${esc((d.fitted_at || "").replace("T", " "))}`;
    $("#fx-status").innerHTML = `<span>${t}</span>`;
    $("#fx-fit").disabled = !!st.running;
  }

  function render() {
    const d = S.data;
    const rows = d.strategies;
    if (!S.sel || !rows.find((x) => x.key === S.sel)) S.sel = rows.slice().sort((a, b) => b.metrics.cagr - a.metrics.cagr)[0]?.key;
    const spy = d.bench.spy.metrics.cagr;
    const winWf = rows.filter((x) => x.metrics.cagr > spy).length;
    const winHs = rows.filter((x) => x.hindsight.cagr > spy).length;
    const gap = med(rows.map((x) => x.hindsight.cagr - x.metrics.cagr));
    const stab = med(rows.map((x) => x.stability));
    $("#fx-summary").innerHTML = `
      <div><span class="k">S&amp;P 500을 이긴 수식 · 사후 적합</span><b>${winHs}<span class="unit">/${rows.length}</span></b></div>
      <div><span class="k">S&amp;P 500을 이긴 수식 · 워크포워드</span><b>${winWf}<span class="unit">/${rows.length}</span></b></div>
      <div><span class="k">과거에 맞춘 착시 (연평균 차이 중앙값)</span><b>${pp(gap)}</b></div>
      <div><span class="k">계수 일관성 중앙값</span><b>${stab == null ? "-" : Math.round(stab * 100) + "%"}</b></div>
      <div><span class="k">같은 기간 S&amp;P 500 · KODEX 200</span><b>${sp(spy)} · ${sp(d.bench.kospi.metrics.cagr)}</b></div>`;
    renderGrid(d, spy);
    renderDetail(d);
    renderChart(d);
    $("#fx-note").textContent =
      `표의 숫자는 워크포워드 연평균(${d.start.slice(0, 4)}년~)이며, 칸을 누르면 아래에 방정식과 사후 적합 결과가 나옵니다. ` +
      `계수 찾기는 무작위 ${d.search.n_random}번 + 주변 탐색 ${d.search.n_local}번입니다. 지표는 원화 환산 종가로 그날까지만 계산하고, ` +
      `결정은 그날 종가, 체결은 다음 거래일 시가, 비용·환율은 위 전략들과 같습니다. 계수 일관성은 해마다 다시 맞춘 계수의 부호가 같은 방향을 유지한 정도로, ` +
      `낮으면 해마다 정반대 규칙이 나왔다는 뜻입니다(잡음에 맞췄을 가능성). 과거 결과는 앞으로의 수익을 보장하지 않습니다.`;
  }

  function renderGrid(d, spy) {
    const objs = Object.entries(d.objectives);
    const by = {};
    d.strategies.forEach((s) => (by[s.key] = s));
    const cell = (s) => {
      if (!s) return `<td class="num">-</td>`;
      const ex = s.metrics.cagr - spy;
      return `<td class="num fx-cell ${s.key === S.sel ? "on" : ""}" data-key="${s.key}" title="${esc(s.name)}">
        <span class="${tone(ex)}">${p1(s.metrics.cagr)}</span><span class="fx-h">${p1(s.hindsight.cagr)}</span></td>`;
    };
    $("#fx-grid thead").innerHTML = `<tr><th>방정식 꼴 \\ 목적함수</th>${objs.map(([, n]) => `<th class="num">${esc(n)}</th>`).join("")}</tr>`;
    const body = d.families.map((f) => {
      const ss = objs.map(([o]) => by[`fx_${f.key}_${o}`]);
      return `<tr><td><b>${esc(f.name)}</b><span class="desc">${esc(f.desc)}</span></td>${ss.map(cell).join("")}</tr>`;
    });
    const medRow = `<tr class="fx-med"><td>중앙값</td>${objs.map(([o]) => {
      const xs = d.strategies.filter((s) => s.objective === o);
      return `<td class="num">${p1(med(xs.map((s) => s.metrics.cagr)))}<span class="fx-h">${p1(med(xs.map((s) => s.hindsight.cagr)))}</span></td>`;
    }).join("")}</tr>`;
    $("#fx-grid tbody").innerHTML = body.join("") + medRow;
    $("#fx-grid").querySelectorAll(".fx-cell").forEach((td) => td.addEventListener("click", () => {
      S.sel = td.dataset.key;
      render();
    }));
  }

  function renderDetail(d) {
    const s = d.strategies.find((x) => x.key === S.sel);
    if (!s) { $("#fx-detail").innerHTML = ""; return; }
    const m = s.metrics, h = s.hindsight, vs = m.vs || {};
    const hold = s.target.length ? s.target.map((t) => `${esc(t.name)} ${p1(t.weight)}`).join(" · ") : "현금";
    $("#fx-detail").innerHTML = `
      <h3>${esc(s.name)}</h3>
      <div class="fx-eq">${esc(s.equation)}</div>
      <div class="muted fx-sub">${new Date().getFullYear()}년에 쓰는 방정식 (그 전 해까지의 데이터로 맞춤) · 변수: ${s.features.map(esc).join(", ")}</div>
      <dl class="fx-kv">
        <dt>워크포워드 연평균</dt><dd>${sp(m.cagr)} <span class="muted">최종 ${man(m.final)}</span></dd>
        <dt>사후 적합 연평균</dt><dd>${sp(h.cagr)} <span class="muted">최종 ${man(h.final)}</span></dd>
        <dt>S&amp;P 500 · KODEX 200 대비</dt><dd>${pp(vs.spy?.excess_cagr)} · ${pp(vs.kospi?.excess_cagr)}</dd>
        <dt>최대 낙폭 (워크포워드 · 사후)</dt><dd><span class="down">${p1(m.mdd)}</span> · <span class="down">${p1(h.mdd)}</span></dd>
        <dt>샤프 (워크포워드 · 사후)</dt><dd>${m.sharpe == null ? "-" : m.sharpe.toFixed(2)} · ${h.sharpe == null ? "-" : h.sharpe.toFixed(2)}</dd>
        <dt>3년 보유 시 S&amp;P 500 이긴 비율</dt><dd>${vs.spy?.rolling3y_win_rate == null ? "-" : Math.round(vs.spy.rolling3y_win_rate * 100) + "%"}</dd>
        <dt>전반 · 후반 연평균</dt><dd>${sp(m.cagr_first_half)} · ${sp(m.cagr_second_half)}</dd>
        <dt>거래 · 비용</dt><dd>${s.trades.toLocaleString("ko-KR")}회 · ${man(s.costs)}</dd>
        <dt>계수 일관성</dt><dd>${s.stability == null ? "-" : Math.round(s.stability * 100) + "%"}</dd>
        <dt>${s.pending ? "다음 거래일 바꿀 비중" : "지금 비중"}</dt><dd>${hold}</dd>
      </dl>
      <details class="sim-years"><summary>연도별 방정식 (해마다 다시 맞춘 계수)</summary>
        <ul class="fx-hist">${s.history.map((x) => `<li><b>${x.year}</b> ${esc(x.equation)}</li>`).join("")}</ul>
      </details>`;
  }

  function renderChart(d) {
    const s = d.strategies.find((x) => x.key === S.sel);
    if (!s) return;
    const lines = [
      { name: "S&P 500 보유", data: d.bench.spy.series, color: "var(--us)", dash: [6, 4] },
      { name: "KODEX 200 보유", data: d.bench.kospi.series, color: "var(--kr)", dash: [6, 4] },
      { name: "워크포워드 (실제로 가능)", data: s.series, color: "var(--accent)", width: 2 },
      { name: "사후 적합 (미래를 앎)", data: s.series_hindsight, color: "var(--muted)", dash: [2, 3] },
    ];
    MSChart.mount($("#fx-chart"), (t) => ({
      ...MSChart.base(t),
      grid: { left: 8, right: 16, top: 40, bottom: 8, containLabel: true },
      legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 14, itemHeight: 4, itemGap: 16,
        textStyle: { color: t.ink, fontSize: 12, fontFamily: MSChart.font } },
      tooltip: { ...MSChart.base(t).tooltip, trigger: "axis",
        formatter: (ps) => `<b>${ps[0].axisValue}</b>` + ps.map((p) =>
          `<div style="margin-top:4px"><i class="sw" style="background:${p.color}"></i>${esc(p.seriesName)} <b>${Math.round(p.value / 1e4).toLocaleString("ko-KR")}만</b></div>`).join("") },
      xAxis: { type: "category", boundaryGap: false, data: d.dates, ...MSChart.axisCommon(t), splitLine: { show: false },
        axisLabel: { ...MSChart.axisCommon(t).axisLabel, formatter: (v) => v.slice(0, 4),
          interval: (i, v) => i > 0 && d.dates[i - 1].slice(0, 4) !== v.slice(0, 4) } },
      yAxis: { type: "log", logBase: 2, scale: true, ...MSChart.axisCommon(t), min: (e) => e.min * 0.9, max: (e) => e.max * 1.05,
        axisLabel: { ...MSChart.axisCommon(t).axisLabel, formatter: (v) => Math.round(v / 1e4).toLocaleString("ko-KR") + "만" } },
      series: lines.map((l) => {
        const c = MSChart.resolve(l.color);
        return { name: l.name, type: "line", data: l.data, showSymbol: false,
          lineStyle: { width: l.width || 1.5, color: c, type: l.dash || "solid" }, itemStyle: { color: c } };
      }),
    }));
  }

  $("#fx-fit").addEventListener("click", () => {
    if (confirm("계수를 처음부터 다시 맞출까요? 1분 정도 걸립니다. (해가 바뀔 때만 결과가 달라집니다)")) startFit();
  });
  document.addEventListener("msa:view", (ev) => { if (ev.detail === "sim") load(true); });
  if (location.hash === "#sim") setTimeout(() => load(true), 0);
})();
