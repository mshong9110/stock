// 차트 공용 도우미 (Apache ECharts, vendor/echarts.min.js 내장 · 오프라인 동작)
// - 색은 CSS 변수(theme.css)에서 읽어 라이트·다크 전환 때 다시 그립니다.
// - 숨겨진 탭에서 만든 차트는 탭이 보일 때 크기를 다시 잡습니다.
(function () {
  const charts = new Map(); // el -> { inst, build }
  const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const font = '"Pretendard Variable", Pretendard, -apple-system, "Malgun Gothic", sans-serif';

  function theme() {
    return {
      ink: cssVar("--ink"), muted: cssVar("--muted"), faint: cssVar("--faint"), grid: cssVar("--grid"),
      card: cssVar("--card"), accent: cssVar("--accent"), up: cssVar("--up"), down: cssVar("--down"),
      tipBg: cssVar("--tip-bg"), line: cssVar("--line"),
    };
  }
  // 'var(--x)' 같은 문자열을 실제 색으로
  function resolve(c) {
    const m = /^var\((--[^)]+)\)$/.exec(String(c || "").trim());
    return m ? cssVar(m[1]) : c;
  }
  function base(t) {
    return {
      backgroundColor: "transparent",
      textStyle: { fontFamily: font, color: t.muted },
      animationDuration: 700, animationEasing: "cubicOut",
      tooltip: {
        backgroundColor: t.tipBg, borderColor: t.line, borderWidth: 1, padding: [10, 12],
        textStyle: { color: t.ink, fontFamily: font, fontSize: 12 },
        extraCssText: "border-radius:12px;box-shadow:0 12px 32px -8px rgba(0,0,0,.45);backdrop-filter:blur(8px);",
      },
    };
  }
  function axisCommon(t) {
    return {
      axisLine: { show: false }, axisTick: { show: false },
      axisLabel: { color: t.faint, fontSize: 11, fontFamily: font },
      splitLine: { lineStyle: { color: t.grid, type: [3, 4] } },
    };
  }

  function mount(el, build) {
    if (!el || !window.echarts) return null;
    let rec = charts.get(el);
    if (!rec) {
      el.innerHTML = "";
      const inst = echarts.init(el, null, { renderer: "canvas" });
      rec = { inst, build };
      charts.set(el, rec);
      new ResizeObserver(() => inst.resize()).observe(el);
    }
    rec.build = build;
    const t = theme();
    rec.inst.setOption(build(t), true);
    return rec.inst;
  }
  function unmount(el) {
    const rec = charts.get(el);
    if (rec) { rec.inst.dispose(); charts.delete(el); }
  }
  // 테마가 바뀌면 모든 차트를 새 색으로
  new MutationObserver(() => {
    const t = theme();
    charts.forEach((rec) => rec.inst.setOption(rec.build(t), true));
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  const gradient = (c, a1 = 0.32, a2 = 0) => new echarts.graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: alpha(c, a1) }, { offset: 1, color: alpha(c, a2) }]);
  function alpha(c, a) {
    c = resolve(c);
    if (/^#([0-9a-f]{6})$/i.test(c)) {
      const n = parseInt(c.slice(1), 16);
      return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
    }
    return c;
  }

  window.MSChart = { mount, unmount, theme, resolve, base, axisCommon, gradient, alpha, font };
})();
