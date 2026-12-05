"""규칙 기반 매매 신호 (주문하지 않음).

구조: 200일선 추세 필터가 '매수 허용' 관문이고, RSI·Williams %R·볼린저·MACD 는 그 안에서 진입 시점을 고릅니다.
청산은 추세 이탈, RSI 과열 차익, ATR 추적 손절 중 켠 것으로 합니다.
같은 규칙으로 보유 기간 전체를 되돌려 돌려 보고(최근 성과), '추세 필터만'과 '단순 보유'와 나란히 보여줍니다.

체결 가정: 신호가 난 날 종가에 체결, 매수·매도마다 편도 비용(fee_pct)을 뺍니다. 배당·환율은 반영하지 않습니다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field

from msa.market import indicators as I


class SignalRules(BaseModel):
    trend_ma: int = Field(200, ge=20, le=300, description="추세 필터 이동평균 기간(일)")
    trend_exit: bool = Field(True, description="종가가 이동평균 아래로 내려가면 매도")
    rsi_on: bool = True
    rsi_period: int = Field(2, ge=2, le=30)
    rsi_buy: float = Field(10, ge=1, le=50)
    rsi_take_profit: bool = True
    rsi_sell: float = Field(90, ge=50, le=99)
    wr_on: bool = False
    wr_period: int = Field(14, ge=2, le=60)
    wr_buy: float = Field(-90, ge=-100, le=-50)
    bb_on: bool = False
    bb_period: int = Field(20, ge=5, le=60)
    bb_k: float = Field(2.0, ge=1.0, le=3.5)
    macd_on: bool = False
    adx_on: bool = False
    adx_min: float = Field(25, ge=10, le=50)
    atr_stop_on: bool = False
    atr_period: int = Field(14, ge=5, le=60)
    atr_mult: float = Field(3.0, ge=1.0, le=6.0)
    fee_pct: float = Field(0.25, ge=0, le=2, description="편도 비용(수수료+세금+슬리피지) %")


class SignalRulesStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> SignalRules:
        try:
            return SignalRules.model_validate(json.loads(self.path.read_text()))
        except (FileNotFoundError, ValueError):
            return SignalRules()

    def save(self, r: SignalRules) -> SignalRules:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(r.model_dump_json(indent=2))
        os.replace(tmp, self.path)
        return r


def _mdd(eq: list[float]) -> float:
    peak, worst = eq[0], 0.0
    for v in eq:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return worst


def run(bars: list, r: SignalRules) -> dict:
    """bars: [(date, o, h, l, c)] 오름차순. 상태 기계로 신호·성과를 계산."""
    d = [b[0] for b in bars]
    h = [b[2] for b in bars]
    l = [b[3] for b in bars]
    c = [b[4] for b in bars]
    n = len(c)
    ma = I.sma(c, r.trend_ma)
    rs = I.rsi(c, r.rsi_period)
    wr = I.williams_r(h, l, c, r.wr_period)
    bb_lo, _, bb_up = I.bollinger(c, r.bb_period, r.bb_k)
    _, _, mh = I.macd(c)
    ax = I.adx(h, l, c)
    at = I.atr(h, l, c, r.atr_period)
    stk, _ = I.stochastic(h, l, c)
    use_osc = r.rsi_on or r.wr_on or r.bb_on or r.macd_on

    start = next((i for i in range(n) if ma[i] is not None), None)
    if start is None:
        raise ValueError(f"데이터 부족: 추세 필터에 {r.trend_ma}일 이상 필요 (현재 {n}일)")

    hold, peak, entry = False, 0.0, 0.0
    eq, bh = [1.0], [1.0]
    trades: list[dict] = []
    marks: list[tuple[int, str]] = []
    exposure = 0
    fee = r.fee_pct / 100
    last_action, last_reasons = None, []

    for i in range(start, n):
        if i > start:
            ret = c[i] / c[i - 1] - 1
            eq.append(eq[-1] * (1 + ret) if hold else eq[-1])
            bh.append(bh[-1] * (1 + ret))
            exposure += hold
        trend_ok = c[i] > ma[i]
        action, reasons = None, []
        if hold:
            peak = max(peak, c[i])
            if r.trend_exit and not trend_ok:
                reasons.append(f"종가가 {r.trend_ma}일선 아래로 이탈")
            if r.rsi_take_profit and r.rsi_on and rs[i] is not None and rs[i] >= r.rsi_sell:
                reasons.append(f"RSI({r.rsi_period}) {rs[i]:.0f} ≥ {r.rsi_sell:.0f} 과열 차익")
            if r.atr_stop_on and at[i] is not None and c[i] < peak - r.atr_mult * at[i]:
                reasons.append(f"추적 손절선(최고가 − {r.atr_mult}×ATR) 이탈")
            if reasons:
                action = "SELL"
        elif trend_ok:
            if not use_osc:
                reasons.append(f"종가가 {r.trend_ma}일선 위 (추세 필터)")
            if r.rsi_on and rs[i] is not None and rs[i] <= r.rsi_buy:
                reasons.append(f"상승 추세 속 RSI({r.rsi_period}) {rs[i]:.0f} ≤ {r.rsi_buy:.0f} 눌림목")
            if r.wr_on and wr[i] is not None and wr[i] <= r.wr_buy:
                reasons.append(f"Williams %R {wr[i]:.0f} ≤ {r.wr_buy:.0f} 과매도")
            if r.bb_on and bb_lo[i] is not None and c[i] < bb_lo[i]:
                reasons.append("볼린저 하단 이탈")
            if r.macd_on and mh[i] is not None and mh[i - 1] is not None and mh[i - 1] <= 0 < mh[i]:
                if not r.adx_on or (ax[i] is not None and ax[i] >= r.adx_min):
                    reasons.append("MACD 신호선 상향 돌파" + (f" (ADX {ax[i]:.0f})" if r.adx_on else ""))
            if reasons:
                action = "BUY"
        if action == "BUY":
            hold, peak, entry = True, c[i], c[i]
            eq[-1] *= 1 - fee
            trades.append({"buy": d[i].isoformat(), "buy_px": c[i]})
            marks.append((i, "B"))
        elif action == "SELL":
            hold = False
            eq[-1] *= 1 - fee
            trades[-1].update({"sell": d[i].isoformat(), "sell_px": c[i], "ret": c[i] / entry * (1 - fee) ** 2 - 1})
            marks.append((i, "S"))
        if i == n - 1:
            last_action, last_reasons = action, reasons

    closed = [t for t in trades if "ret" in t]
    days = n - 1 - start
    tail = 160
    t0 = max(start, n - tail)

    def v(x):
        return None if x[-1] is None else round(x[-1], 4)

    snap = {
        "close": c[-1], "ma": v(ma), "rsi": v(rs), "williams_r": v(wr), "stoch_k": v(stk),
        "macd_hist": v(mh), "adx": v(ax), "atr": v(at),
        "bb_pct": None if bb_lo[-1] is None or bb_up[-1] == bb_lo[-1] else round((c[-1] - bb_lo[-1]) / (bb_up[-1] - bb_lo[-1]), 3),
        "stop": round(peak - r.atr_mult * at[-1], 4) if hold and at[-1] is not None else None,
    }
    trend_ok = c[-1] > ma[-1]
    if last_action == "BUY":
        label, tone = "매수 신호", "buy"
    elif last_action == "SELL":
        label, tone = "매도 신호", "sell"
    elif hold:
        label, tone = "보유 유지", "hold"
    elif trend_ok:
        label, tone = "매수 대기 (진입 조건 기다림)", "wait"
    else:
        label, tone = "관망 (하락 추세)", "off"
    if not last_reasons:
        last_reasons = [f"{r.trend_ma}일선 {'위' if trend_ok else '아래'}"] + (["보유 중, 청산 조건 없음"] if hold else [])
    return {
        "label": label, "tone": tone, "holding": hold, "reasons": last_reasons, "as_of": d[-1].isoformat(),
        "snapshot": snap,
        "perf": {
            "start": d[start].isoformat(), "days": days, "ret": eq[-1] - 1, "mdd": _mdd(eq),
            "bh_ret": bh[-1] - 1, "bh_mdd": _mdd(bh), "trades": len(trades),
            "win_rate": (sum(1 for t in closed if t["ret"] > 0) / len(closed)) if closed else None,
            "exposure": exposure / days if days else 0,
        },
        "chart": {
            "close": [round(x, 4) for x in c[t0:]], "ma": [None if x is None else round(x, 4) for x in ma[t0:]],
            "marks": [[i - t0, m] for i, m in marks if i >= t0],
        },
        "recent_trades": trades[-5:][::-1],
    }


def trend_only(r: SignalRules) -> SignalRules:
    return r.model_copy(update={"rsi_on": False, "wr_on": False, "bb_on": False, "macd_on": False, "atr_stop_on": False,
                                "trend_exit": True})


def evaluate(bars_by_symbol: dict, names: dict, rules: SignalRules, order: list[str]) -> list[dict]:
    out = []
    for sym in order:
        if sym not in bars_by_symbol:
            continue
        bars, cur, src = bars_by_symbol[sym]
        row = {"symbol": sym, "name": names.get(sym, sym), "currency": cur, "source": src}
        try:
            res = run(bars, rules)
            base = run(bars, trend_only(rules))["perf"]
            res["perf"]["trend_ret"], res["perf"]["trend_mdd"] = base["ret"], base["mdd"]
            row.update(res, error=None)
        except Exception as e:  # noqa: BLE001
            row["error"] = str(e)[:160]
        out.append(row)
    return out
