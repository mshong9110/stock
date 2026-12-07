"""가상 계좌 계산.

규칙
- 모든 가격은 원화로 환산해서 계산합니다 (미국 ETF = 달러 가격 × 그날 원/달러 환율).
- 전략은 결정일 i 의 종가까지만 볼 수 있습니다 (Ctx 가 i 이후 값을 돌려주지 않음).
- 결정은 다음 거래일 i+1 의 시가에 체결합니다. 그날 그 시장이 쉬면 직전 종가로 체결합니다.
- 매수·매도마다 시장별 편도 비용(수수료+슬리피지, 미국은 환전 비용 포함)을 뺍니다.
- 세금·배당·현금 이자는 반영하지 않습니다 (가격 데이터에 배당이 없음).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from msa.sim.universe import BY_SYMBOL, FX

# 편도 비용 (비율). 국내: 수수료 0.015% + 슬리피지 0.05%. 미국: 수수료 0.1% + 환전 0.1% + 슬리피지 0.05%
COSTS = {"KR": 0.00065, "US": 0.0025}
MIN_TRADE = 0.005  # 총자산의 0.5% 미만 조정은 하지 않음 (잔거래 방지)


@dataclass
class Panel:
    dates: list[date]
    close: dict[str, list[float | None]]  # 원화, 휴장일은 직전 값으로 채움, 상장 전 None
    open_: dict[str, list[float | None]]  # 원화, 실제 거래가 있던 날만
    first: dict[str, int]  # 첫 데이터 위치

    def index_on_or_after(self, d: date) -> int | None:
        for i, x in enumerate(self.dates):
            if x >= d:
                return i
        return None


def build_panel(raw: dict[str, list[tuple]], fx_rows: list[tuple], start: date | None = None,
                end: date | None = None) -> Panel:
    """raw: 심볼 -> [(date, open, close)]. 달력은 모든 종목 거래일의 합집합(평일)."""
    days = sorted({d for rows in raw.values() for d, _, _ in rows
                   if d.weekday() < 5 and (start is None or d >= start) and (end is None or d <= end)})
    fx_map = {d: c for d, _, c in fx_rows}
    fx_days = sorted(fx_map)
    fx: list[float | None] = []
    j, last = 0, (fx_map[fx_days[0]] if fx_days else None)
    for d in days:
        while j < len(fx_days) and fx_days[j] <= d:
            last = fx_map[fx_days[j]]
            j += 1
        fx.append(last)

    close: dict[str, list[float | None]] = {}
    open_: dict[str, list[float | None]] = {}
    first: dict[str, int] = {}
    for sym, rows in raw.items():
        a = BY_SYMBOL.get(sym)
        usd = a is not None and a.currency == "USD"
        bars = {d: (o, c) for d, o, c in rows}
        cl: list[float | None] = []
        op: list[float | None] = []
        prev = None
        for i, d in enumerate(days):
            rate = (fx[i] or 0) if usd else 1.0
            b = bars.get(d)
            if b and rate:
                prev = b[1] * rate
                op.append(b[0] * rate)
                first.setdefault(sym, i)
            else:
                op.append(None)
            cl.append(prev)
        close[sym], open_[sym] = cl, op
    return Panel(days, close, open_, first)


class Ctx:
    """전략이 결정일 i 에 볼 수 있는 정보. i 이후 데이터는 돌려주지 않습니다."""

    def __init__(self, p: Panel, i: int, holdings: dict[str, float] | None = None):
        self.p, self.i = p, i
        self.today = p.dates[i]
        self.holdings = holdings or {}  # 현재 비중

    def has(self, sym: str, days: int = 0) -> bool:
        f = self.p.first.get(sym)
        return f is not None and f <= self.i - days and self.p.close[sym][self.i] is not None

    def px(self, sym: str, back: int = 0) -> float | None:
        if back < 0:
            raise ValueError("미래 가격은 볼 수 없습니다")
        k = self.i - back
        return self.p.close[sym][k] if sym in self.p.close and k >= self.p.first.get(sym, 10**9) else None

    def ret(self, sym: str, days: int) -> float | None:
        a, b = self.px(sym), self.px(sym, days)
        return a / b - 1 if a and b else None

    def sma(self, sym: str, n: int) -> float | None:
        if not self.has(sym, n - 1):
            return None
        xs = self.p.close[sym][self.i - n + 1: self.i + 1]
        return sum(xs) / n  # type: ignore[arg-type]

    def vol(self, sym: str, n: int = 60) -> float | None:
        if not self.has(sym, n):
            return None
        xs = self.p.close[sym][self.i - n: self.i + 1]
        r = [xs[k + 1] / xs[k] - 1 for k in range(n)]  # type: ignore[operator]
        m = sum(r) / n
        return math.sqrt(sum((x - m) ** 2 for x in r) / (n - 1)) * math.sqrt(252)


Decide = Callable[[Ctx, int], dict[str, float]]


@dataclass(frozen=True)
class Strategy:
    key: str
    name: str
    desc: str
    group: str  # bench | basic | pick
    schedule: str  # once | monthly | quarterly
    decide: Decide
    no_sell: bool = False  # 분할 매수: 목표보다 많아도 팔지 않음
    version: str = "1"


@dataclass
class Result:
    dates: list[date]
    equity: list[float]
    trades: list[dict] = field(default_factory=list)
    costs: float = 0.0
    turnover: float = 0.0
    target: dict[str, float] = field(default_factory=dict)  # 마지막 결정 (다음 체결 예정 포함)
    target_date: date | None = None
    weights: dict[str, float] = field(default_factory=dict)  # 마지막 날 실제 비중
    pending: bool = False  # 마지막 결정이 아직 체결 전


def _is_rebalance(p: Panel, i: int, start: int, schedule: str) -> bool:
    if i == start:
        return True
    if schedule == "once" or i + 1 >= len(p.dates):
        return False
    month_end = p.dates[i + 1].month != p.dates[i].month
    if schedule == "monthly":
        return month_end
    if schedule == "quarterly":
        return month_end and p.dates[i].month in (3, 6, 9, 12)
    raise ValueError(schedule)


def run(p: Panel, s: Strategy, start: int, capital: float, costs: dict[str, float] | None = None) -> Result:
    costs = costs or COSTS
    units: dict[str, float] = {}
    cash = capital
    res = Result([], [])
    pending: dict[str, float] | None = None
    n_dec = 0

    def rate(sym: str) -> float:
        a = BY_SYMBOL.get(sym)
        return costs.get(a.market if a else "KR", 0.0)

    for i in range(start, len(p.dates)):
        if pending is not None:
            cash = _execute(p, i, pending, units, cash, res, rate, s.no_sell)
            pending = None
        value = cash + sum(u * (p.close[k][i] or 0) for k, u in units.items())
        res.dates.append(p.dates[i])
        res.equity.append(value)
        if _is_rebalance(p, i, start, s.schedule):  # 마지막 날 결정은 '체결 예정'으로 남음
            w = {k: v for k, v in s.decide(Ctx(p, i, _weights(p, i, units, value)), n_dec).items() if v > 1e-9}
            n_dec += 1
            res.target, res.target_date = w, p.dates[i]
            pending = w
    res.pending = pending is not None
    last = len(p.dates) - 1
    res.weights = _weights(p, last, units, res.equity[-1] if res.equity else capital)
    return res


def _weights(p: Panel, i: int, units: dict[str, float], value: float) -> dict[str, float]:
    if value <= 0:
        return {}
    return {k: u * (p.close[k][i] or 0) / value for k, u in units.items() if u > 0}


def _exec_px(p: Panel, sym: str, i: int) -> float | None:
    o = p.open_[sym][i] if sym in p.open_ else None
    if o:
        return o
    return p.close[sym][i - 1] if sym in p.close and i > 0 else None


def _execute(p: Panel, i: int, target: dict[str, float], units: dict[str, float], cash: float, res: Result,
             rate: Callable[[str], float], no_sell: bool) -> float:
    syms = set(target) | set(units)
    px = {k: _exec_px(p, k, i) for k in syms}
    value = cash + sum(u * (px[k] or 0) for k, u in units.items())
    if value <= 0:
        return cash
    d = p.dates[i]
    # 매도 먼저
    if not no_sell:
        for k in sorted(units):
            if not px[k]:
                continue
            cur = units[k] * px[k]
            want = target.get(k, 0.0) * value
            amt = cur - want
            if amt > 0 and (want == 0 or amt > MIN_TRADE * value):
                fee = amt * rate(k)
                units[k] -= amt / px[k]
                if units[k] * px[k] < 1:
                    units.pop(k)
                cash += amt - fee
                res.costs += fee
                res.turnover += amt
                res.trades.append({"date": d.isoformat(), "symbol": k, "side": "sell", "amount": round(amt)})
    # 매수
    for k in sorted(target, key=lambda x: -target[x]):
        if not px[k]:
            continue
        cur = units.get(k, 0.0) * px[k]
        need = target[k] * value - cur
        if need <= MIN_TRADE * value:
            continue
        r = rate(k)
        amt = min(need, cash / (1 + r))
        if amt <= 1:
            continue
        units[k] = units.get(k, 0.0) + amt / px[k]
        cash -= amt * (1 + r)
        res.costs += amt * r
        res.turnover += amt
        res.trades.append({"date": d.isoformat(), "symbol": k, "side": "buy", "amount": round(amt)})
    return cash


__all__ = ["COSTS", "Ctx", "Panel", "Result", "Strategy", "build_panel", "run", "FX"]
