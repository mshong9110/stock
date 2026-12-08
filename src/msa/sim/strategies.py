"""비교할 투자 방법 50개.

묶음
- bench    기준선: S&P 500, KODEX 200 보유
- alloc    자산배분: 정해진 비중을 들고 주기적으로 맞춤 (유명 포트폴리오)
- tactical 전술 배분·추세: 시장 상황(이동평균·모멘텀)에 따라 월 1회 또는 매일 바꿈
- pick     종목 추천: 후보 ETF 중 규칙으로 골라 담음
- swing    단타·스윙: 일봉 지표로 며칠 단위로 사고팖
- lever    레버리지 ETF 를 쓰는 고수익·고위험 전략

모든 규칙은 결정하는 날까지의 가격만 봅니다. 유명 전략은 원래 쓰는 자산이 없으면 비슷한 ETF 로 바꾸었고 설명에 적었습니다.
기술 지표·모멘텀이 '현지 통화'로 계산되는 전략(미국 자산 위주)은 원 설계를 따르기 위해서이고, 평가는 모두 원화입니다.
"""

from __future__ import annotations

from msa.sim.engine import Ctx, Strategy
from msa.sim.universe import ASSETS, BENCH_KR, BENCH_US, SAFE_KR, SAFE_US

HIST = 260  # 모멘텀 계산에 필요한 최소 거래일 (약 1년)
TOP_N = 3
CASH = "BIL"  # 미 단기국채: '현금' 자리. 원 전략이 현금·단기채로 피하는 경우
M10 = 210  # 10개월 이동평균 ≈ 210 거래일

KR_SECTORS = ["091160", "091170", "091180", "102970", "117460", "266420", "139260", "305720", "229200"]
US_SECTORS = ["XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "XLB"]


# ---- 공통 도우미 ----------------------------------------------------------------
def _fixed(w: dict[str, float]):
    return lambda ctx, n: {k: v for k, v in w.items() if ctx.has(k)}


def _avail(ctx: Ctx, syms, days: int = 0) -> list[str]:
    return [s for s in syms if ctx.has(s, days)]


def _safe(ctx: Ctx) -> str | None:
    """방어 자산: 미국·한국 국채 중 최근 6개월이 나은 쪽. 둘 다 손실이면 현금."""
    cands = [(ctx.ret(s, 126), s) for s in (SAFE_US, SAFE_KR) if ctx.has(s, 126)]
    cands = [c for c in cands if c[0] is not None and c[0] > 0]
    return max(cands)[1] if cands else None


def _cash(ctx: Ctx) -> dict[str, float]:
    return {CASH: 1.0} if ctx.has(CASH) else {}


def _m13612(ctx: Ctx, s: str) -> float | None:
    """켈러(Keller)의 13612W 모멘텀: 1·3·6·12개월 수익률을 12:4:2:1 로 가중."""
    rs = [ctx.ret_l(s, d) for d in (21, 63, 126, 252)]
    if any(r is None for r in rs):
        return None
    return (12 * rs[0] + 4 * rs[1] + 2 * rs[2] + rs[3]) / 4  # type: ignore[operator]


def _above(ctx: Ctx, s: str, n: int) -> bool:
    ma = ctx.ind(s, "sma", n)
    c = ctx.close_l(s)
    return ma is not None and c is not None and c > ma


def _toggle(ctx: Ctx, sym: str, enter: bool, exit_: bool, key: str = "in") -> dict[str, float]:
    """단타용 상태 기계: 들고 있지 않으면 enter 때 사고, 들고 있으면 exit_ 때 팝니다."""
    if not ctx.has(sym):
        return {}
    held = ctx.state.get(key, False)
    if held and exit_:
        held = False
    elif not held and enter:
        held = True
    ctx.state[key] = held
    return {sym: 1.0} if held else {}


# ---- 기존 (버전 1 유지) ------------------------------------------------------------
def _dca(ctx: Ctx, n: int) -> dict[str, float]:
    return {BENCH_US: min(1.0, (n + 1) / 12)}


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


def _pool(ctx: Ctx) -> list[str]:
    return [a.symbol for a in ASSETS if a.kind == "equity" and a.pick and ctx.has(a.symbol, HIST)]


def _eligible(ctx: Ctx) -> list[tuple[str, float]]:
    """후보: 1년 이상 데이터가 있고, 200일선 위에 있고, 모멘텀이 플러스인 주식형 ETF."""
    out = []
    for s in _pool(ctx):
        sc, ma = _momentum_score(ctx, s), ctx.sma(s, 200)
        if sc is not None and sc > 0 and ma and ctx.px(s) > ma:
            out.append((s, sc))
    return out


def _fill(picks: list[str], ctx: Ctx, n: int = TOP_N) -> dict[str, float]:
    w = {s: 1 / n for s in picks}
    left = 1 - len(picks) / n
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


# ---- 전술 배분 ------------------------------------------------------------------
def _gem(ctx: Ctx, n: int) -> dict[str, float]:
    rs = {s: ctx.ret_l(s, 252) for s in ("SPY", "EFA", CASH)}
    if None in rs.values():
        return _cash(ctx)
    best = "SPY" if rs["SPY"] >= rs["EFA"] else "EFA"
    return {best: 1.0} if rs[best] > rs[CASH] else {"AGG": 1.0}


def _gtaa(ctx: Ctx, n: int) -> dict[str, float]:
    out: dict[str, float] = {}
    for s in ("SPY", "EFA", "IEF", "VNQ", "DBC"):
        k = s if _above(ctx, s, M10) else CASH
        out[k] = out.get(k, 0) + 0.2
    return out


def _gtaa_top3(ctx: Ctx, n: int) -> dict[str, float]:
    sc = []
    for s in ("SPY", "EFA", "IEF", "VNQ", "DBC"):
        rs = [ctx.ret_l(s, d) for d in (21, 63, 126, 252)]
        if None not in rs:
            sc.append((sum(rs) / 4, s))
    out: dict[str, float] = {}
    for _, s in sorted(sc, reverse=True)[:3]:
        k = s if _above(ctx, s, M10) else CASH
        out[k] = out.get(k, 0) + 1 / 3
    return out or _cash(ctx)


def _vaa(ctx: Ctx, n: int) -> dict[str, float]:
    off = {s: _m13612(ctx, s) for s in ("SPY", "EFA", "EEM", "AGG")}
    de = {s: _m13612(ctx, s) for s in ("LQD", "IEF", "SHY")}
    if None in off.values() or None in de.values():
        return _cash(ctx)
    if all(v > 0 for v in off.values()):
        return {max(off, key=off.get): 1.0}
    return {max(de, key=de.get): 1.0}


def _daa(ctx: Ctx, n: int) -> dict[str, float]:
    risky = ["SPY", "IWM", "QQQ", "VGK", "EWJ", "EEM", "VNQ", "DBC", "GLD", "TLT", "HYG", "LQD"]
    sc = {s: _m13612(ctx, s) for s in risky}
    sc = {s: v for s, v in sc.items() if v is not None}
    canary = [_m13612(ctx, s) for s in ("EEM", "AGG")]
    prot = {s: _m13612(ctx, s) for s in ("SHY", "IEF", "LQD")}
    prot = {s: v for s, v in prot.items() if v is not None}
    if None in canary or not sc or not prot:
        return _cash(ctx)
    bad = sum(c <= 0 for c in canary)
    best_p = max(prot, key=prot.get)
    top6 = sorted(sc, key=sc.get, reverse=True)[:6]
    if bad == 0:
        return {s: 1 / 6 for s in top6}
    if bad == 1:
        w = {s: 1 / 12 for s in top6}
        w[best_p] = w.get(best_p, 0) + 0.5
        return w
    return {best_p: 1.0}


def _adm(ctx: Ctx, n: int) -> dict[str, float]:
    sc = {}
    for s in ("SPY", "EFA"):
        rs = [ctx.ret_l(s, d) for d in (21, 63, 126)]
        if None not in rs:
            sc[s] = sum(rs) / 3
    if not sc:
        return _cash(ctx)
    best = max(sc, key=sc.get)
    return {best: 1.0} if sc[best] > 0 else {"TLT": 1.0}


def _spy_10m(ctx: Ctx, n: int) -> dict[str, float]:
    return {"SPY": 1.0} if _above(ctx, "SPY", M10) else {"IEF": 1.0}


def _vol_target(ctx: Ctx, n: int) -> dict[str, float]:
    v = ctx.vol("SPY", 60)
    if not v:
        return {"SPY": 1.0}
    w = min(1.0, 0.12 / v)
    out = {"SPY": w}
    if w < 1 and ctx.has(CASH):
        out[CASH] = 1 - w
    return out


def _risk_parity(ctx: Ctx, n: int) -> dict[str, float]:
    inv = {}
    for s in ("SPY", "TLT", "GLD", "DBC"):
        v = ctx.vol(s, 60)
        if v:
            inv[s] = 1 / v
    tot = sum(inv.values())
    return {s: x / tot for s, x in inv.items()} if tot else _cash(ctx)


def _golden_cross(ctx: Ctx, n: int) -> dict[str, float]:
    a, b = ctx.ind("SPY", "sma", 50), ctx.ind("SPY", "sma", 200)
    return {"SPY": 1.0} if a and b and a > b else _cash(ctx)


def _spy_200d(ctx: Ctx, n: int) -> dict[str, float]:
    return {"SPY": 1.0} if _above(ctx, "SPY", 200) else _cash(ctx)


def _donchian(ctx: Ctx, n: int) -> dict[str, float]:
    c, hh, ll = ctx.close_l("SPY"), ctx.ind("SPY", "hh", 55), ctx.ind("SPY", "ll", 20)
    if c is None or hh is None or ll is None:
        return {}
    return _toggle(ctx, "SPY", c > hh, c < ll)


# ---- 종목 추천 ------------------------------------------------------------------
def _sector_top(syms: list[str], k: int, safe: str, use_local: bool):
    def f(ctx: Ctx, n: int) -> dict[str, float]:
        sc = []
        for s in _avail(ctx, syms, HIST):
            if use_local:
                a, b = ctx.close_l(s, 21), ctx.close_l(s, 252)
            else:
                a, b = ctx.px(s, 21), ctx.px(s, 252)
            if a and b:
                sc.append((a / b - 1, s))  # 12-1 모멘텀: 최근 1개월은 빼고 본 1년 수익률
        sc.sort(reverse=True)
        out: dict[str, float] = {}
        for r, s in sc[:k]:
            key = s if r > 0 else safe
            out[key] = out.get(key, 0) + 1 / k
        return out or ({safe: 1.0} if ctx.has(safe) else {})
    return f


def _rs_top1(ctx: Ctx, n: int) -> dict[str, float]:
    el = sorted(_eligible(ctx), key=lambda x: -x[1])
    return _fill([el[0][0]] if el else [], ctx, 1)


def _high52(ctx: Ctx, n: int) -> dict[str, float]:
    sc = []
    for s in _pool(ctx):
        xs = [ctx.px(s, b) for b in range(0, 252, 5)]
        if None in xs:
            continue
        ma = ctx.sma(s, 200)
        if ma and ctx.px(s) > ma:
            sc.append((ctx.px(s) / max(xs), s))
    sc.sort(reverse=True)
    return _fill([s for _, s in sc[:TOP_N]], ctx)


def _low_vol(ctx: Ctx, n: int) -> dict[str, float]:
    vs = [(ctx.vol(s, 120), s) for s in _pool(ctx)]
    vs = sorted(v for v in vs if v[0])
    return {s: 1 / TOP_N for _, s in vs[:TOP_N]}


# ---- 단타·스윙 (일봉, 매일 판단) -----------------------------------------------------
def _rsi2(sym: str):
    def f(ctx: Ctx, n: int) -> dict[str, float]:
        r, c, ma5 = ctx.ind(sym, "rsi", 2), ctx.close_l(sym), ctx.ind(sym, "sma", 5)
        if r is None or c is None or ma5 is None:
            return {}
        return _toggle(ctx, sym, r < 10 and _above(ctx, sym, 200), c > ma5)
    return f


def _rsi2_multi(ctx: Ctx, n: int) -> dict[str, float]:
    held = ctx.state.get("sym")
    if held:
        c, ma5 = ctx.close_l(held), ctx.ind(held, "sma", 5)
        if c is not None and ma5 is not None and c > ma5:
            held = None
    if not held:
        cands = []
        for s in ("SPY", "QQQ", "IWM", "EFA"):
            r = ctx.ind(s, "rsi", 2)
            if r is not None and r < 10 and _above(ctx, s, 200):
                cands.append((r, s))
        held = min(cands)[1] if cands else None
    ctx.state["sym"] = held
    return {held: 1.0} if held else {}


def _bb_revert(ctx: Ctx, n: int) -> dict[str, float]:
    c = ctx.close_l("SPY")
    lo, mid = ctx.ind("SPY", "bb", 20, 2.0, part=0), ctx.ind("SPY", "bb", 20, 2.0, part=1)
    if c is None or lo is None or mid is None:
        return {}
    return _toggle(ctx, "SPY", c < lo, c > mid)


def _macd(ctx: Ctx, n: int) -> dict[str, float]:
    h = ctx.ind("SPY", "macd", part=2)
    return {"SPY": 1.0} if h is not None and h > 0 else {}


def _ibs(ctx: Ctx, n: int) -> dict[str, float]:
    if not ctx.traded("SPY"):
        return {"SPY": 1.0} if ctx.state.get("in") else {}
    o, h, l, c = ctx.bar("SPY")
    if h <= l:
        return {"SPY": 1.0} if ctx.state.get("in") else {}
    ibs = (c - l) / (h - l)
    return _toggle(ctx, "SPY", ibs < 0.2, ibs > 0.8)


def _williams(ctx: Ctx, n: int) -> dict[str, float]:
    w = ctx.ind("SPY", "wr", 10)
    if w is None:
        return {}
    return _toggle(ctx, "SPY", w < -90 and _above(ctx, "SPY", 200), w > -20)


def _down3(ctx: Ctx, n: int) -> dict[str, float]:
    cs = [ctx.close_l("SPY", b) for b in range(4)]
    if None in cs:
        return {}
    down3 = cs[0] < cs[1] < cs[2] < cs[3]
    return _toggle(ctx, "SPY", down3 and _above(ctx, "SPY", 200), cs[0] > cs[1])


def _double7(ctx: Ctx, n: int) -> dict[str, float]:
    c, hh, ll = ctx.close_l("SPY"), ctx.ind("SPY", "hh", 7), ctx.ind("SPY", "ll", 7)
    if c is None or hh is None or ll is None:
        return {}
    return _toggle(ctx, "SPY", c < ll and _above(ctx, "SPY", 200), c > hh)


# ---- 레버리지 -------------------------------------------------------------------
def _tqqq_200(ctx: Ctx, n: int) -> dict[str, float]:
    return {"TQQQ": 1.0} if ctx.has("TQQQ") and _above(ctx, "QQQ", 200) else _cash(ctx)


S = Strategy
STRATEGIES: list[Strategy] = [
    # 기준선
    S("bh_spy", "S&P 500 보유", "미국 대표 지수 ETF(SPY)를 처음에 사서 계속 보유. 기준선", "bench", "once", _fixed({BENCH_US: 1.0})),
    S("bh_kospi", "KODEX 200 보유", "국내 대표 지수 ETF(KODEX 200)를 처음에 사서 계속 보유. 기준선", "bench", "once",
      _fixed({BENCH_KR: 1.0})),
    # 자산배분
    S("mix", "한미 반반", "S&P 500 50% + KODEX 200 50%, 분기 리밸런싱", "alloc", "quarterly",
      _fixed({BENCH_US: 0.5, BENCH_KR: 0.5})),
    S("sixty_forty", "주식 60 · 채권 40 (한미)", "S&P 500·KODEX 200 각 30%, 미 국채·국고채 각 20%. 분기 리밸런싱", "alloc",
      "quarterly", _fixed({BENCH_US: 0.3, BENCH_KR: 0.3, SAFE_US: 0.2, SAFE_KR: 0.2})),
    S("us_6040", "미국 60/40", "S&P 500 60% + 미 국채 7-10년 40%. 가장 널리 쓰이는 기본 배분", "alloc", "quarterly",
      _fixed({"SPY": 0.6, "IEF": 0.4}), source="전통적 균형 포트폴리오"),
    S("permanent", "영구 포트폴리오", "주식·장기국채·금·현금(단기국채) 각 25%. 어떤 경기에도 버티도록 설계", "alloc", "quarterly",
      _fixed({"SPY": 0.25, "TLT": 0.25, "GLD": 0.25, "BIL": 0.25}), source="해리 브라운"),
    S("all_weather", "올웨더 (단순화)", "주식 30, 장기국채 40, 중기국채 15, 금 7.5, 원자재 7.5", "alloc", "quarterly",
      _fixed({"SPY": 0.30, "TLT": 0.40, "IEF": 0.15, "GLD": 0.075, "DBC": 0.075}), source="레이 달리오 (토니 로빈스가 소개한 단순화 버전)"),
    S("golden_butterfly", "골든 버터플라이", "대형주·소형가치주·장기국채·단기국채·금 각 20%", "alloc", "quarterly",
      _fixed({"SPY": 0.2, "IWN": 0.2, "TLT": 0.2, "SHY": 0.2, "GLD": 0.2}), source="Portfolio Charts (Tyler)"),
    S("three_fund", "보글헤드 3펀드", "미국 주식 48, 해외 선진국 32, 종합채권 20 (예시 비중). 저비용 인덱스 3개", "alloc", "quarterly",
      _fixed({"SPY": 0.48, "EFA": 0.32, "AGG": 0.20}), source="존 보글 / Bogleheads"),
    S("yale", "예일 기금 모델", "미국 30, 선진국 15, 신흥국 5, 리츠 20, 국채 15, 물가연동채 15", "alloc", "quarterly",
      _fixed({"SPY": 0.30, "EFA": 0.15, "EEM": 0.05, "VNQ": 0.20, "IEF": 0.15, "TIP": 0.15}), source="데이비드 스웬슨"),
    S("ivy5", "아이비 5자산", "미국·선진국 주식, 국채, 리츠, 원자재 각 20% 고정", "alloc", "quarterly",
      _fixed({"SPY": 0.2, "EFA": 0.2, "IEF": 0.2, "VNQ": 0.2, "DBC": 0.2}), source="메브 파버 '아이비 포트폴리오'"),
    S("coffeehouse", "커피하우스", "종합채권 40, 대형·대형가치·소형·소형가치·해외·리츠 각 10", "alloc", "quarterly",
      _fixed({"AGG": 0.4, "SPY": 0.1, "IWD": 0.1, "IWM": 0.1, "IWN": 0.1, "EFA": 0.1, "VNQ": 0.1}), source="빌 슐타이스"),
    S("buffett", "버핏 90/10", "S&P 500 90% + 단기국채 10%. 버핏이 유족에게 남긴 지침", "alloc", "quarterly",
      _fixed({"SPY": 0.9, "SHY": 0.1}), source="워런 버핏 2013년 주주서한"),
    S("kr_5050", "국내 주식·채권 반반", "KODEX 200 50% + 국고채 3년 50%, 분기 리밸런싱", "alloc", "quarterly",
      _fixed({BENCH_KR: 0.5, SAFE_KR: 0.5})),
    S("dca", "S&P 500 분할 매수", "원금을 12개월에 나눠 매달 S&P 500을 삽니다. 판 적은 없음", "alloc", "monthly", _dca, no_sell=True),
    S("bh_qqq", "나스닥 100 보유", "QQQ를 처음에 사서 계속 보유", "alloc", "once", _fixed({"QQQ": 1.0})),
    S("bh_schd", "미국 배당성장 보유", "SCHD를 처음에 사서 계속 보유 (배당 미반영이라 실제보다 낮게 나옴)", "alloc", "once",
      _fixed({"SCHD": 1.0})),
    # 전술 배분·추세
    S("trend", "추세 추종 (한미)", "S&P 500·KODEX 200 각 절반. 200일선 아래면 그 절반은 국채. 월 1회", "tactical", "monthly", _trend),
    S("dual", "듀얼 모멘텀 (한미)", "S&P 500과 KODEX 200 중 1년 수익률이 높은 쪽에 전부. 둘 다 마이너스면 국채. 월 1회",
      "tactical", "monthly", _dual),
    S("gem", "글로벌 주식 모멘텀 (GEM)", "미국·해외 주식 중 1년 수익률이 높은 쪽, 그것이 단기국채보다 못하면 종합채권. 월 1회",
      "tactical", "monthly", _gem, source="게리 안토나치 '듀얼 모멘텀 투자'"),
    S("gtaa", "GTAA 5자산 (10개월선)", "5개 자산 각 20%, 10개월 이동평균 아래면 그 몫은 단기국채. 월 1회", "tactical", "monthly", _gtaa,
      source="메브 파버 (2007)"),
    S("gtaa_top3", "GTAA 상위 3", "5개 자산 중 1·3·6·12개월 평균 수익률 상위 3개, 10개월선 아래면 단기국채. 월 1회", "tactical",
      "monthly", _gtaa_top3, source="메브 파버 (공격형 변형)"),
    S("vaa", "VAA 공격형", "공격 자산 4개 모멘텀이 모두 플러스면 그중 1등, 하나라도 마이너스면 방어 자산 1등. 월 1회", "tactical",
      "monthly", _vaa, source="볼프강 켈러 (2017)"),
    S("daa", "DAA (경계 자산)", "신흥국·종합채권 모멘텀으로 위험을 감지해 공격 상위 6개와 방어 자산 비율을 조절. 월 1회",
      "tactical", "monthly", _daa, source="볼프강 켈러 (2018)"),
    S("adm", "가속 듀얼 모멘텀", "미국·해외 주식 중 1·3·6개월 평균 수익률이 높은 쪽, 마이너스면 장기국채. 월 1회 (해외 소형주 대신 선진국)",
      "tactical", "monthly", _adm, source="EngineeredPortfolio"),
    S("spy_10m", "S&P 500 10개월선", "S&P 500이 10개월 이동평균 위면 보유, 아래면 국채. 월 1회", "tactical", "monthly", _spy_10m,
      source="메브 파버"),
    S("vol_target", "변동성 타깃 S&P 500", "최근 변동성이 크면 S&P 500 비중을 줄여 연 변동성 12%에 맞춤, 나머지는 단기국채. 월 1회",
      "tactical", "monthly", _vol_target),
    S("risk_parity", "리스크 패리티", "주식·장기국채·금·원자재를 변동성의 역수 비중으로 (덜 흔들리는 자산을 더 많이). 월 1회",
      "tactical", "monthly", _risk_parity, source="브리지워터 등 (단순화)"),
    S("golden_cross", "골든크로스 S&P 500", "50일선이 200일선 위면 보유, 아래면 단기국채. 매일 판단", "tactical", "daily", _golden_cross),
    S("spy_200d", "S&P 500 200일선 (매일)", "종가가 200일선 위면 보유, 아래면 단기국채. 매일 판단", "tactical", "daily", _spy_200d),
    S("donchian", "터틀 돌파 (55/20일)", "55일 최고가를 넘으면 사고 20일 최저가 아래로 빠지면 팖. S&P 500, 매일 판단", "tactical",
      "daily", _donchian, source="리처드 데니스 터틀 트레이딩 (단순화)"),
    # 종목 추천
    S("mom_top", "추천: 모멘텀 상위 3", f"후보 ETF {sum(a.kind == 'equity' and a.pick for a in ASSETS)}개 중 3·6·12개월 평균 수익률이 "
      "가장 높은 3개를 매달 고릅니다. 200일선 아래 종목은 제외, 빈 자리는 국채", "pick", "monthly", _mom_top),
    S("mom_lowvol", "추천: 모멘텀 + 저변동", "모멘텀 순위와 최근 60일 변동성 순위를 더해 상위 3개를 매달 고릅니다. "
      "오르면서도 덜 흔들리는 종목 우선", "pick", "monthly", _mom_lowvol),
    S("us_sector_top3", "추천: 미국 업종 상위 3", "미국 9개 업종 ETF 중 최근 1년(마지막 1개월 제외) 수익률 상위 3개. 마이너스면 국채. 월 1회",
      "pick", "monthly", _sector_top(US_SECTORS, 3, "IEF", True), source="섹터 로테이션 (Faber 2010 등)"),
    S("kr_sector_top2", "추천: 국내 업종 상위 2", "국내 업종 ETF 9개 중 최근 1년(마지막 1개월 제외) 수익률 상위 2개. 마이너스면 국고채. 월 1회",
      "pick", "monthly", _sector_top(KR_SECTORS, 2, SAFE_KR, False)),
    S("rs_top1", "추천: 상대강도 1등 집중", "모멘텀 상위 3과 같은 점수로 1등 한 종목에만 전부. 집중 투자", "pick", "monthly", _rs_top1),
    S("high52", "추천: 52주 신고가 근접", "52주 최고가에 가장 가까운 종목 3개 (200일선 위만). 월 1회", "pick", "monthly", _high52,
      source="George & Hwang (2004)"),
    S("low_vol", "추천: 저변동성 3", "최근 6개월 변동성이 가장 낮은 종목 3개. '덜 흔들리는 종목이 장기 성과가 좋다'는 이상 현상",
      "pick", "monthly", _low_vol, source="저변동성 이상 현상 (Baker 외 2011)"),
    # 단타·스윙
    S("rsi2_spy", "RSI(2) 단타 S&P 500", "200일선 위에서 RSI(2)가 10 아래로 과매도면 사고, 종가가 5일선을 넘으면 팖. 매일 판단",
      "swing", "daily", _rsi2("SPY"), source="래리 코너스"),
    S("rsi2_kospi", "RSI(2) 단타 KODEX 200", "같은 규칙을 KODEX 200에 적용. 매일 판단", "swing", "daily", _rsi2(BENCH_KR),
      source="래리 코너스"),
    S("rsi2_multi", "RSI(2) 4종목 순환", "S&P 500·나스닥·소형주·선진국 중 가장 과매도된 하나를 사고 5일선 위에서 팖. 매일 판단",
      "swing", "daily", _rsi2_multi, source="래리 코너스 (변형)"),
    S("bb_revert", "볼린저 밴드 역추세", "종가가 볼린저 하단(20일, 2σ) 아래면 사고 중간선 위면 팖. S&P 500, 매일 판단", "swing",
      "daily", _bb_revert, source="존 볼린저"),
    S("macd", "MACD 추세", "MACD가 시그널선 위면 S&P 500 보유, 아래면 현금. 매일 판단", "swing", "daily", _macd,
      source="제럴드 아펠"),
    S("ibs", "IBS 역추세", "종가가 그날 고가·저가 범위 아래 20%에서 끝나면 사고 위 20%면 팖. S&P 500, 매일 판단", "swing",
      "daily", _ibs),
    S("williams", "윌리엄스 %R 역추세", "200일선 위에서 %R(10)이 -90 아래면 사고 -20 위면 팖. S&P 500, 매일 판단", "swing",
      "daily", _williams, source="래리 윌리엄스"),
    S("down3", "3일 연속 하락 매수", "200일선 위에서 3일 연속 하락하면 사고 처음 오른 날 팖. S&P 500, 매일 판단", "swing",
      "daily", _down3),
    S("double7", "더블 세븐", "200일선 위에서 7일 최저 종가를 깨면 사고 7일 최고 종가를 넘으면 팖. S&P 500, 매일 판단", "swing",
      "daily", _double7, source="래리 코너스"),
    # 레버리지
    S("hedgefundie", "헤지펀디 (UPRO 55 / TMF 45)", "S&P 500 3배 55% + 장기국채 3배 45%, 분기 리밸런싱. 수익도 손실도 큼",
      "lever", "quarterly", _fixed({"UPRO": 0.55, "TMF": 0.45}), source="Hedgefundie (Bogleheads 포럼, 2019)"),
    S("tqqq_200", "TQQQ 200일선", "나스닥 100이 200일선 위면 나스닥 3배(TQQQ), 아래면 단기국채. 매일 판단", "lever", "daily",
      _tqqq_200),
    S("bh_tqqq", "TQQQ 보유", "나스닥 100 3배를 처음에 사서 계속 보유. 큰 하락에 매우 취약", "lever", "once", _fixed({"TQQQ": 1.0})),
]
BY_KEY = {s.key: s for s in STRATEGIES}
GROUPS = {"bench": "기준", "alloc": "자산배분", "tactical": "전술·추세", "pick": "종목 추천", "swing": "단타·스윙",
          "lever": "레버리지", "ai": "AI"}
