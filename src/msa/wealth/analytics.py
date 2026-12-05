"""순자산, 월별 추이, 목표 배분·리밸런싱, 현금흐름 달력, 세금 추정 계산. 저장소와 화면에 의존하지 않는 순수 함수입니다."""

from __future__ import annotations

from calendar import monthrange
from collections import OrderedDict
from decimal import ROUND_HALF_UP, Decimal

from msa.portfolio.service import PortfolioView
from msa.wealth.store import (
    CASHFLOW_LABEL,
    LIABILITY_LABEL,
    WITHHOLD,
    Cashflow,
    CashflowKind,
    Liability,
    TaxKind,
)

ZERO = Decimal(0)


def _r(v: Decimal, q: str = "1") -> Decimal:
    return v.quantize(Decimal(q), rounding=ROUND_HALF_UP)


# ---- 순자산 ---------------------------------------------------------------
def net_worth(view: PortfolioView, liabilities: list[Liability]) -> dict:
    assets = view.total_value_krw
    debt = sum((x.balance for x in liabilities), ZERO)
    monthly = sum((x.monthly_payment or ZERO for x in liabilities), ZERO)
    interest = sum((x.balance * (x.rate or ZERO) / 100 for x in liabilities), ZERO)
    by_kind = []
    for k, label in LIABILITY_LABEL.items():
        xs = [x for x in liabilities if x.kind == k]
        if xs:
            v = sum((x.balance for x in xs), ZERO)
            by_kind.append({"key": k.value, "label": label, "value_krw": v,
                            "weight": _r(v / debt, "0.0001") if debt else ZERO})
    return {
        "assets_krw": assets,
        "liabilities_krw": debt,
        "net_worth_krw": assets - debt,
        "debt_ratio": _r(debt / assets, "0.0001") if assets else None,  # 부채 / 총자산
        "monthly_payment_krw": monthly,
        "annual_interest_krw": _r(interest),
        "by_kind": by_kind,
    }


# ---- 자산 추이 -------------------------------------------------------------
def daily_series(history: list[dict], liab: dict[str, float]) -> list[dict]:
    """일별 스냅샷에 부채를 붙여 순자산을 계산. 부채 기록이 없는 날은 직전 값을 씁니다."""
    out, last = [], 0.0
    for h in history:
        last = liab.get(h["day"], last)
        out.append({**h, "liabilities_krw": last, "net_worth_krw": h["total_value_krw"] - last})
    return out


def monthly_summary(daily: list[dict]) -> list[dict]:
    """월말(그 달 마지막 스냅샷) 기준 월별 증감과 수익률.

    투자수익 = 총자산 증감 - 투자원금 증감 (입금·매수로 늘어난 원금은 수익에서 뺍니다).
    수익률 = 투자수익 / 전월말 총자산. 원금을 모르는 자산의 가치 변동은 수익으로 잡힙니다.
    """
    months: OrderedDict[str, dict] = OrderedDict()
    for d in daily:
        months[d["day"][:7]] = d  # 그 달의 마지막 값
    firsts: dict[str, dict] = {}
    for d in daily:
        firsts.setdefault(d["day"][:7], d)
    out = []
    prev = None
    for m, end in months.items():
        start = prev or firsts[m]
        dv = end["total_value_krw"] - start["total_value_krw"]
        dc = end["total_cost_krw"] - start["total_cost_krw"]
        gain = dv - dc
        out.append({
            "month": m,
            "end_day": end["day"],
            "total_value_krw": end["total_value_krw"],
            "net_worth_krw": end["net_worth_krw"],
            "liabilities_krw": end["liabilities_krw"],
            "change_krw": dv,
            "net_change_krw": end["net_worth_krw"] - start["net_worth_krw"],
            "principal_change_krw": dc,
            "gain_krw": gain,
            "return_rate": round(gain / start["total_value_krw"], 6) if start["total_value_krw"] else None,
            "partial": prev is None,  # 첫 달은 월초가 아닌 첫 기록부터
        })
        prev = end
    return out


# ---- 목표 배분 · 리밸런싱 ------------------------------------------------------
ALLOC_GROUPS = OrderedDict([
    ("STOCK", ("주식", ("STOCK_KR", "STOCK_US"))),
    ("CRYPTO", ("코인", ("CRYPTO",))),
    ("REAL_ESTATE", ("부동산", ("REAL_ESTATE",))),
    ("CASH", ("현금", ("CASH",))),
    ("OTHER", ("기타", ("OTHER",))),
])
DEFAULT_TARGETS = {"STOCK": 40, "CRYPTO": 5, "REAL_ESTATE": 40, "CASH": 15, "OTHER": 0}


def allocation(view: PortfolioView, targets: dict, band: float = 5.0, exclude_real_estate: bool = False,
               extra_cash: Decimal = ZERO) -> dict:
    """현재 비중과 목표 비중의 차이, 목표로 맞추기 위한 매수(+)·매도(-) 금액.

    exclude_real_estate: 부동산은 쉽게 사고팔 수 없으므로 빼고 나머지끼리 비중을 맞춥니다.
    extra_cash: 새로 넣을 돈. 팔지 않고 이 돈만으로 목표에 가까워지게 나누는 '매수만' 안도 계산합니다.
    """
    cur = {g: ZERO for g in ALLOC_GROUPS}
    for b in view.by_class:
        for g, (_, keys) in ALLOC_GROUPS.items():
            if b.key in keys:
                cur[g] += b.value_krw
    groups = [g for g in ALLOC_GROUPS if not (exclude_real_estate and g == "REAL_ESTATE")]
    tgt = {g: Decimal(str(targets.get(g, 0) or 0)) for g in groups}
    tsum = sum(tgt.values(), ZERO)
    total = sum((cur[g] for g in groups), ZERO)
    new_total = total + extra_cash
    rows = []
    for g in groups:
        tw = tgt[g] / 100
        cw = cur[g] / total if total else ZERO
        drift = (cw - tw) * 100  # %p
        target_value = tw * total
        rows.append({
            "key": g, "label": ALLOC_GROUPS[g][0], "value_krw": cur[g],
            "weight": _r(cw, "0.0001"), "target": tgt[g], "drift_pp": _r(drift, "0.01"),
            "target_value_krw": _r(target_value), "adjust_krw": _r(target_value - cur[g]),
            "out_of_band": abs(drift) > Decimal(str(band)) and total > 0,
            "buy_only_krw": ZERO,
        })
    if extra_cash > 0:
        need = {r["key"]: max(ZERO, tgt[r["key"]] / 100 * new_total - r["value_krw"]) for r in rows}
        s = sum(need.values(), ZERO)
        for r in rows:
            r["buy_only_krw"] = _r(need[r["key"]] * extra_cash / s) if s else ZERO
    trades = sum((abs(r["adjust_krw"]) for r in rows), ZERO) / 2
    return {
        "rows": rows, "total_krw": total, "target_sum": tsum, "band": band, "extra_cash": extra_cash,
        "exclude_real_estate": exclude_real_estate, "turnover_krw": _r(trades),
        "needs_rebalance": any(r["out_of_band"] for r in rows), "targets_valid": tsum == 100,
    }


# ---- 현금흐름 달력 ------------------------------------------------------------
def cashflow_calendar(year: int, items: list[Cashflow], liabilities: list[Liability], usd_krw: Decimal | None) -> dict:
    fx = usd_krw or ZERO
    months = []
    for m in range(1, 13):
        last = monthrange(year, m)[1]
        events = []
        for c in items:
            if m not in c.months:
                continue
            gross = c.amount * (fx if c.currency == "USD" else 1)
            tax = gross * WITHHOLD[c.tax_kind]
            events.append({"id": c.id, "day": min(c.pay_day, last), "kind": c.kind.value, "label": CASHFLOW_LABEL[c.kind],
                           "name": c.name, "symbol": c.symbol, "currency": c.currency, "amount": c.amount,
                           "gross_krw": _r(gross), "tax_krw": _r(tax), "net_krw": _r(gross - tax), "flow": "in"})
        for x in liabilities:
            if x.monthly_payment:
                events.append({"id": x.id, "day": min(x.pay_day or 25, last), "kind": "DEBT", "label": "상환",
                               "name": x.name, "gross_krw": -x.monthly_payment, "tax_krw": ZERO,
                               "net_krw": -x.monthly_payment, "flow": "out"})
        events.sort(key=lambda e: (e["day"], e["flow"]))
        inc = [e for e in events if e["flow"] == "in"]
        out = [e for e in events if e["flow"] == "out"]
        months.append({
            "month": m, "events": events,
            "income_gross_krw": sum((e["gross_krw"] for e in inc), ZERO),
            "income_net_krw": sum((e["net_krw"] for e in inc), ZERO),
            "debt_payment_krw": -sum((e["net_krw"] for e in out), ZERO),
        })
    by_kind = []
    for k, label in CASHFLOW_LABEL.items():
        g = sum((e["gross_krw"] for mo in months for e in mo["events"] if e["kind"] == k.value), ZERO)
        n = sum((e["net_krw"] for mo in months for e in mo["events"] if e["kind"] == k.value), ZERO)
        if g:
            by_kind.append({"key": k.value, "label": label, "gross_krw": g, "net_krw": n})
    gross = sum((m["income_gross_krw"] for m in months), ZERO)
    net = sum((m["income_net_krw"] for m in months), ZERO)
    debt = sum((m["debt_payment_krw"] for m in months), ZERO)
    return {
        "year": year, "usd_krw": usd_krw, "months": months, "by_kind": by_kind,
        "annual_gross_krw": gross, "annual_net_krw": net, "annual_tax_krw": gross - net,
        "monthly_avg_net_krw": _r(net / 12), "annual_debt_payment_krw": debt,
        "missing_fx": usd_krw is None and any(c.currency == "USD" for c in items),
    }


# ---- 세금 추정 -------------------------------------------------------------
OVERSEAS_DEDUCTION = Decimal(2_500_000)
OVERSEAS_RATE = Decimal("0.22")  # 양도소득세 20% + 지방소득세 2%
FIN_INCOME_THRESHOLD = Decimal(20_000_000)  # 금융소득 종합과세 기준 (이자+배당, 연간)


def overseas_cgt(gain: Decimal) -> Decimal:
    return _r(max(ZERO, gain - OVERSEAS_DEDUCTION) * OVERSEAS_RATE)


def tax_estimate(view: PortfolioView, calendar: dict, by_tax: dict[str, Decimal], realized_ytd: Decimal,
                 other_fin_income: Decimal) -> dict:
    """해외주식 양도소득세와 배당·이자 소득세 추정.

    realized_ytd: 올해 이미 실현한 해외주식 손익 합계 (사용자 입력, 손실은 음수)
    other_fin_income: 현금흐름에 넣지 않은 다른 이자·배당 (예금 이자 등, 사용자 입력)
    """
    us = [p for p in view.positions if p.asset_class == "STOCK_US" and p.pl_krw is not None]
    unreal_gain = sum((p.pl_krw for p in us if p.pl_krw > 0), ZERO)
    unreal_loss = sum((p.pl_krw for p in us if p.pl_krw < 0), ZERO)
    unreal = unreal_gain + unreal_loss
    overseas = {
        "realized_ytd_krw": realized_ytd,
        "tax_on_realized_krw": overseas_cgt(realized_ytd),
        "unrealized_krw": unreal, "unrealized_gain_krw": unreal_gain, "unrealized_loss_krw": unreal_loss,
        "tax_if_sell_all_krw": overseas_cgt(realized_ytd + unreal),
        "tax_free_room_krw": max(ZERO, OVERSEAS_DEDUCTION - realized_ytd),
        "deduction_krw": OVERSEAS_DEDUCTION, "rate": OVERSEAS_RATE,
        "positions": [{"symbol": p.symbol, "name": p.name, "pl_krw": p.pl_krw, "value_krw": p.value_krw}
                      for p in sorted(us, key=lambda p: p.pl_krw, reverse=True)],
    }
    kr, usd, intr = by_tax.get("KR_DIV", ZERO), by_tax.get("US_DIV", ZERO), by_tax.get("INTEREST", ZERO)
    fin = kr + usd + intr + other_fin_income
    excess = max(ZERO, fin - FIN_INCOME_THRESHOLD)
    dividend = {
        "kr_dividend_krw": kr, "us_dividend_krw": usd, "interest_krw": intr,
        "other_fin_income_krw": other_fin_income,
        "withheld_krw": _r(calendar["annual_tax_krw"] + other_fin_income * WITHHOLD[TaxKind.INTEREST]),
        "financial_income_krw": fin, "threshold_krw": FIN_INCOME_THRESHOLD, "excess_krw": excess,
        "comprehensive": excess > 0, "no_withholding_krw": by_tax.get("NONE", ZERO),
    }
    return {"year": calendar["year"], "overseas": overseas, "dividend": dividend}


def gross_by_tax_kind(items: list[Cashflow], usd_krw: Decimal | None) -> dict[str, Decimal]:
    fx = usd_krw or ZERO
    out: dict[str, Decimal] = {k.value: ZERO for k in TaxKind}
    for c in items:
        g = c.amount * len(c.months) * (fx if c.currency == "USD" else 1)
        key = c.tax_kind.value
        if c.kind == CashflowKind.RENT:
            key = "NONE"
        out[key] += g
    return {k: _r(v) for k, v in out.items()}
