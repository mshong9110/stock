"""비교할 투자 방법.

'종목 추천' 전략(pick)은 결정하는 날까지의 가격만 보고 후보 ETF 중에서 고릅니다.
오늘 알고 있는 결과로 과거 종목을 고르면 실험이 의미가 없어지므로, 고르는 규칙 자체를 시험합니다.
"""

from __future__ import annotations

from msa.sim.engine import Ctx, Strategy
from msa.sim.universe import ASSETS, BENCH_KR, BENCH_US, SAFE_KR, SAFE_US

HIST = 260  # 모멘텀 계산에 필요한 최소 거래일 (약 1년)
TOP_N = 3


def _fixed(w: dict[str, float]):
    return lambda ctx, n: {k: v for k, v in w.items() if ctx.has(k)}


def _dca(ctx: Ctx, n: int) -> dict[str, float]:
    return {BENCH_US: min(1.0, (n + 1) / 12)}


def _safe(ctx: Ctx) -> str | None:
    """방어 자산: 미국·한국 국채 중 최근 6개월이 나은 쪽. 둘 다 손실이면 현금."""
    cands = [(ctx.ret(s, 126), s) for s in (SAFE_US, SAFE_KR) if ctx.has(s, 126)]
    cands = [c for c in cands if c[0] is not None and c[0] > 0]
    return max(cands)[1] if cands else None


def _trend(ctx: Ctx, n: int) -> dict[str, float]:
    out: dict[str, float] = {}
    for eq, safe in ((BENCH_US, SAFE_US), (BENCH_KR, SAFE_KR)):
        ma = ctx.sma(eq, 200)
        if ma and ctx.px(eq) > ma:
            out[eq] = out.get(eq, 0) + 0.5
        elif ctx.has(safe):
            out[safe] = out.get(safe, 0) + 0.5
    return out


def _dual(ctx: Ctx, n: int) -> dict[str, float]:
    rs = [(ctx.ret(s, 252), s) for s in (BENCH_US, BENCH_KR) if ctx.has(s, 252)]
    rs = [r for r in rs if r[0] is not None]
    if rs:
        best = max(rs)
        if best[0] > 0:
            return {best[1]: 1.0}
    s = _safe(ctx)
    return {s: 1.0} if s else {}


def _momentum_score(ctx: Ctx, sym: str) -> float | None:
    rs = [ctx.ret(sym, d) for d in (63, 126, 252)]
    return None if any(r is None for r in rs) else sum(rs) / 3  # type: ignore[arg-type]


def _eligible(ctx: Ctx) -> list[tuple[str, float]]:
    """후보: 1년 이상 데이터가 있고, 200일선 위에 있고, 모멘텀이 플러스인 주식형 ETF."""
    out = []
    for a in ASSETS:
        if a.kind != "equity" or not ctx.has(a.symbol, HIST):
            continue
        sc, ma = _momentum_score(ctx, a.symbol), ctx.sma(a.symbol, 200)
        if sc is not None and sc > 0 and ma and ctx.px(a.symbol) > ma:
            out.append((a.symbol, sc))
    return out


def _fill(picks: list[str], ctx: Ctx) -> dict[str, float]:
    w = {s: 1 / TOP_N for s in picks}
    left = 1 - len(picks) / TOP_N
    if left > 1e-9:
        s = _safe(ctx)
        if s:
            w[s] = w.get(s, 0) + left
    return w


def _mom_top(ctx: Ctx, n: int) -> dict[str, float]:
    el = sorted(_eligible(ctx), key=lambda x: -x[1])
    return _fill([s for s, _ in el[:TOP_N]], ctx)


def _mom_lowvol(ctx: Ctx, n: int) -> dict[str, float]:
    el = _eligible(ctx)
    vols = {s: ctx.vol(s, 60) for s, _ in el}
    el = [(s, sc) for s, sc in el if vols[s]]
    if not el:
        return _fill([], ctx)
    by_mom = {s: r for r, (s, _) in enumerate(sorted(el, key=lambda x: -x[1]))}
    by_vol = {s: r for r, s in enumerate(sorted((s for s, _ in el), key=lambda s: vols[s]))}
    ranked = sorted(el, key=lambda x: (by_mom[x[0]] + by_vol[x[0]], by_mom[x[0]]))
    return _fill([s for s, _ in ranked[:TOP_N]], ctx)


STRATEGIES: list[Strategy] = [
    Strategy("bh_spy", "S&P 500 보유", "미국 대표 지수 ETF(SPY)를 처음에 사서 계속 보유합니다. 기준선", "bench", "once",
             _fixed({BENCH_US: 1.0})),
    Strategy("bh_kospi", "KODEX 200 보유", "국내 대표 지수 ETF(KODEX 200)를 처음에 사서 계속 보유합니다. 기준선", "bench",
             "once", _fixed({BENCH_KR: 1.0})),
    Strategy("mix", "한미 반반", "S&P 500 50% + KODEX 200 50%, 분기마다 비중을 다시 맞춥니다", "basic", "quarterly",
             _fixed({BENCH_US: 0.5, BENCH_KR: 0.5})),
    Strategy("sixty_forty", "주식 60 · 채권 40", "S&P 500 30%, KODEX 200 30%, 미 국채 20%, 국고채 20%. 분기 리밸런싱",
             "basic", "quarterly", _fixed({BENCH_US: 0.3, BENCH_KR: 0.3, SAFE_US: 0.2, SAFE_KR: 0.2})),
    Strategy("dca", "S&P 500 분할 매수", "원금을 12개월에 나눠 매달 S&P 500을 삽니다. 판 적은 없음", "basic", "monthly",
             _dca, no_sell=True),
    Strategy("trend", "추세 추종", "S&P 500·KODEX 200 각 절반. 200일선 아래로 내려가면 그 절반은 국채로 옮깁니다. 월 1회 점검",
             "basic", "monthly", _trend),
    Strategy("dual", "듀얼 모멘텀", "S&P 500과 KODEX 200 중 1년 수익률이 높은 쪽에 전부. 둘 다 마이너스면 국채. 월 1회",
             "basic", "monthly", _dual),
    Strategy("mom_top", "추천: 모멘텀 상위 3", f"후보 ETF {sum(a.kind == 'equity' for a in ASSETS)}개 중 3·6·12개월 평균 수익률이 "
             "가장 높은 3개를 매달 고릅니다. 200일선 아래 종목은 제외, 빈 자리는 국채", "pick", "monthly", _mom_top),
    Strategy("mom_lowvol", "추천: 모멘텀 + 저변동", "모멘텀 순위와 최근 60일 변동성 순위를 더해 상위 3개를 매달 고릅니다. "
             "오르면서도 덜 흔들리는 종목 우선", "pick", "monthly", _mom_lowvol),
]
BY_KEY = {s.key: s for s in STRATEGIES}
