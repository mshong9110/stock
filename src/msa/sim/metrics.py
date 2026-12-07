"""성과 지표. 입력은 날짜와 원화 평가금액(일별)."""

from __future__ import annotations

import math
from datetime import date
from statistics import median


def _years(d0: date, d1: date) -> float:
    return max((d1 - d0).days / 365.25, 1e-9)


def cagr(v0: float, v1: float, d0: date, d1: date) -> float | None:
    if v0 <= 0 or v1 <= 0:
        return None
    y = _years(d0, d1)
    return (v1 / v0) ** (1 / y) - 1 if y >= 0.5 else v1 / v0 - 1


def drawdown(eq: list[float], dates: list[date]) -> dict:
    peak, peak_i, worst, w_peak, w_trough = eq[0], 0, 0.0, 0, 0
    longest, under_since = 0, None
    for i, v in enumerate(eq):
        if v >= peak:
            if under_since is not None:
                longest = max(longest, (dates[i] - dates[under_since]).days)
                under_since = None
            peak, peak_i = v, i
        else:
            if under_since is None:
                under_since = peak_i
            dd = v / peak - 1
            if dd < worst:
                worst, w_peak, w_trough = dd, peak_i, i
    if under_since is not None:
        longest = max(longest, (dates[-1] - dates[under_since]).days)
    return {"mdd": worst, "mdd_from": dates[w_peak].isoformat(), "mdd_to": dates[w_trough].isoformat(),
            "longest_underwater_days": longest}


def month_ends(dates: list[date], eq: list[float]) -> list[tuple[date, float]]:
    out = []
    for i, d in enumerate(dates):
        if i + 1 == len(dates) or dates[i + 1].month != d.month:
            out.append((d, eq[i]))
    return out


def yearly(dates: list[date], eq: list[float]) -> dict[int, float]:
    out: dict[int, float] = {}
    prev = eq[0]
    for i, d in enumerate(dates):
        if i + 1 == len(dates) or dates[i + 1].year != d.year:
            out[d.year] = eq[i] / prev - 1 if prev else 0.0
            prev = eq[i]
    return out


def summarize(dates: list[date], eq: list[float], benches: dict[str, list[float]]) -> dict:
    """benches: 이름 -> 같은 날짜의 벤치마크 평가금액."""
    n = len(eq)
    if n < 2:
        return {"days": n}
    rets = [eq[i] / eq[i - 1] - 1 for i in range(1, n) if eq[i - 1] > 0]
    mean = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / max(len(rets) - 1, 1))
    down = math.sqrt(sum(min(r, 0) ** 2 for r in rets) / len(rets))
    vol = sd * math.sqrt(252)
    c = cagr(eq[0], eq[-1], dates[0], dates[-1])
    dd = drawdown(eq, dates)
    out = {
        "start": dates[0].isoformat(), "end": dates[-1].isoformat(), "days": n,
        "final": eq[-1], "total_return": eq[-1] / eq[0] - 1, "cagr": c, "vol": vol,
        "sharpe": mean * 252 / vol if vol else None,  # 무위험 수익률 0% 가정
        "sortino": mean * 252 / (down * math.sqrt(252)) if down else None,
        **dd,
        "calmar": c / -dd["mdd"] if c is not None and dd["mdd"] < 0 else None,
        "yearly": yearly(dates, eq),
    }
    # 절반씩 나눠 본 연평균: 한 기간에만 잘 맞은 방법인지 확인
    h = n // 2
    out["cagr_first_half"] = cagr(eq[0], eq[h], dates[0], dates[h])
    out["cagr_second_half"] = cagr(eq[h], eq[-1], dates[h], dates[-1])

    me = month_ends(dates, eq)
    vs: dict[str, dict] = {}
    for name, b in benches.items():
        bc = cagr(b[0], b[-1], dates[0], dates[-1])
        bme = month_ends(dates, b)
        mr = [(me[k][1] / me[k - 1][1]) - (bme[k][1] / bme[k - 1][1]) for k in range(1, len(me))]
        # 3년 단위: 매달 시작점을 바꿔 가며 3년씩 보유했을 때 벤치마크를 이긴 비율
        wins, excess = [], []
        for k in range(len(me)):
            j = k + 36
            if j >= len(me):
                break
            a = cagr(me[k][1], me[j][1], me[k][0], me[j][0])
            bb = cagr(bme[k][1], bme[j][1], bme[k][0], bme[j][0])
            if a is not None and bb is not None:
                wins.append(a > bb)
                excess.append(a - bb)
        vs[name] = {
            "excess_cagr": c - bc if c is not None and bc is not None else None,
            "monthly_win_rate": sum(x > 0 for x in mr) / len(mr) if mr else None,
            "rolling3y_win_rate": sum(wins) / len(wins) if wins else None,
            "rolling3y_median_excess": median(excess) if excess else None,
            "rolling3y_windows": len(wins),
        }
    out["vs"] = vs
    return out
