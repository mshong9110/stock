"""내 집 찾기: 지금 자금과 대출로 지정한 지역에서 어떤 아파트를 살 수 있는지 계산합니다.

- 가격 기준은 국토교통부 실거래가(최근 거래 중앙값). 현재 매물 호가는 공식 API 가 없어 사용자가 직접 입력합니다.
- 대출 규정은 2025년 10·15 대책 기준 기본값입니다. 규정·금리는 자주 바뀌므로 화면에서 고칠 수 있고,
  실제 한도는 은행·주택금융공사 심사로 정해집니다. 결과는 참고용 추정치입니다.
- 세금·비용: 1주택 취득세(+지방교육세, 85㎡ 초과 농특세), 중개보수 상한, 법무·기타 0.2%.
"""

from __future__ import annotations

import statistics
import time
from datetime import date

from msa.wealth import realestate as R

RULES_NOTE = "2025년 10·15 대책 기준 기본값. 규정·금리는 바뀔 수 있어 실제 한도는 은행 상담으로 확인하세요."

# 규제지역(투기과열지구·조정대상지역, 10·15 대책): 서울 25개구 + 경기 12곳. 화면에서 지역별로 고칠 수 있음
REGULATED_GG = {"41290", "41210", "41131", "41133", "41135", "41111", "41115", "41117", "41173", "41465", "41430", "41450"}


def is_regulated(lawd_cd: str) -> bool:
    return lawd_cd.startswith("11") or lawd_cd in REGULATED_GG


def is_capital_area(lawd_cd: str) -> bool:
    return lawd_cd[:2] in ("11", "41", "28")  # 서울·경기·인천


# 상품 기본값. ltv/ltv_first: 비규제·생애최초, 규제지역은 ltv_reg. cap: 상품 한도. price_max·income_max: 자격
PRODUCTS: dict[str, dict] = {
    "bank": {"name": "일반 주택담보대출", "rate": 4.0, "years": 40, "dsr": True,
             "ltv": 0.70, "ltv_first": 0.80, "ltv_first_capital": 0.70, "ltv_reg": 0.40, "ltv_reg_first": 0.70,
             "cap": None, "price_max": None, "income_max": None, "income_max_first": None,
             "desc": "은행 주담대. DSR 40%(스트레스 금리 포함), 수도권·규제지역은 집값에 따라 최대 6억·4억·2억"},
    "bogeum": {"name": "보금자리론", "rate": 4.2, "years": 40, "dsr": False, "dti": 0.60,
               "ltv": 0.70, "ltv_first": 0.80, "ltv_first_capital": 0.70, "ltv_reg": 0.70, "ltv_reg_first": 0.70,
               "cap": 360_000_000, "cap_first": 420_000_000, "price_max": 600_000_000,
               "income_max": 70_000_000, "income_max_first": 70_000_000, "income_max_newlywed": 85_000_000,
               "desc": "주택금융공사 고정금리. 집값 6억 이하, 부부 소득 7천만 이하(신혼 8,500만), 한도 3.6억(생애최초 4.2억)"},
    "didim": {"name": "디딤돌대출", "rate": 3.5, "years": 30, "dsr": False, "dti": 0.60,
              "ltv": 0.70, "ltv_first": 0.80, "ltv_first_capital": 0.70, "ltv_reg": 0.70, "ltv_reg_first": 0.70,
              "cap": 250_000_000, "cap_first": 300_000_000, "cap_newlywed": 400_000_000,
              "price_max": 500_000_000, "price_max_newlywed": 600_000_000,
              "income_max": 60_000_000, "income_max_first": 70_000_000, "income_max_newlywed": 85_000_000,
              "desc": "주택도시기금. 무주택, 집값 5억 이하(신혼 6억), 소득 6천만 이하(생애최초 7천만·신혼 8,500만), 한도 2.5억(생애최초 3억·신혼 4억)"},
}

DEFAULT_PROFILE = {
    "regions": [],  # [{"lawd_cd": "11680", "regulated": true}]
    "cash": None,  # 쓸 수 있는 현금. None 이면 금융자산(현금·주식·코인) 합계
    "extra_cash": 0,  # 기존 집 매도금·가족 지원 등 더할 돈
    "income": 60_000_000,  # 연소득 (부부 합산)
    "first_home": True,  # 생애최초
    "newlywed": False,
    "homeless": True,  # 무주택
    "repay_existing": False,  # 기존 대출을 다 갚는다고 보고 DSR·DTI 계산 (기존 집 매도 등)
    "products": ["bank", "bogeum", "didim"],
    "rates": {},  # 상품별 금리 덮어쓰기
    "stress": {"capital": 3.0, "local": 0.75},  # 스트레스 DSR 가산금리 %p
    "dsr": 0.40,
    "months": 6,
    "min_area": 0,
    "max_area": 0,
}


# ---- 비용 ---------------------------------------------------------------------
def acquisition_tax(price: float, area: float | None, first_home: bool) -> float:
    """1주택(무주택자) 취득세 + 지방교육세 + (85㎡ 초과) 농어촌특별세."""
    eok = price / 1e8
    if eok <= 6:
        rate = 0.01
    elif eok <= 9:
        rate = (eok * 2 / 3 - 3) / 100
    else:
        rate = 0.03
    tax = price * rate
    tax += tax * 0.1  # 지방교육세 (취득세의 10%)
    if area and area > 85:
        tax += price * 0.002
    if first_home and price <= 12e8:
        tax -= min(2_000_000, price * rate)  # 생애최초 취득세 감면 (최대 200만 원)
    return max(tax, 0.0)


def brokerage(price: float) -> float:
    """중개보수 상한 (매매)."""
    if price < 5e7:
        return min(price * 0.006, 250_000)
    if price < 2e8:
        return min(price * 0.005, 800_000)
    if price < 9e8:
        return price * 0.004
    if price < 12e8:
        return price * 0.005
    if price < 15e8:
        return price * 0.006
    return price * 0.007


def costs(price: float, area: float | None, first_home: bool) -> dict:
    t, b, o = acquisition_tax(price, area, first_home), brokerage(price), price * 0.002
    return {"tax": round(t), "brokerage": round(b), "other": round(o), "total": round(t + b + o)}


# ---- 대출 ---------------------------------------------------------------------
def payment(principal: float, rate_pct: float, years: int) -> float:
    """원리금균등 월 상환액."""
    if principal <= 0:
        return 0.0
    r, n = rate_pct / 100 / 12, years * 12
    return principal / n if r == 0 else principal * r / (1 - (1 + r) ** -n)


def principal_for(monthly: float, rate_pct: float, years: int) -> float:
    if monthly <= 0:
        return 0.0
    r, n = rate_pct / 100 / 12, years * 12
    return monthly * n if r == 0 else monthly * (1 - (1 + r) ** -n) / r


def loan_limit(key: str, price: float, prof: dict, regulated: bool, capital: bool,
               existing_annual: float) -> dict | None:
    """그 가격의 집을 살 때 이 상품으로 빌릴 수 있는 최대 금액. 자격이 안 되면 None."""
    p = PRODUCTS[key]
    rate = float(prof.get("rates", {}).get(key) or p["rate"])
    first, newly, income = bool(prof.get("first_home")), bool(prof.get("newlywed")), float(prof.get("income") or 0)
    if key != "bank" and not prof.get("homeless", True):
        return None
    pmax = p.get("price_max_newlywed") if newly and p.get("price_max_newlywed") else p.get("price_max")
    if pmax and price > pmax:
        return None
    imax = (p.get("income_max_newlywed") if newly and p.get("income_max_newlywed") else None) \
        or (p.get("income_max_first") if first else None) or p.get("income_max")
    if imax and income > imax:
        return None
    if regulated:
        ltv = p["ltv_reg_first"] if first else p["ltv_reg"]
    elif first:
        ltv = p["ltv_first_capital"] if capital else p["ltv_first"]
    else:
        ltv = p["ltv"]
    limits = {"LTV": ltv * price}
    cap = (p.get("cap_newlywed") if newly and p.get("cap_newlywed") else None) \
        or (p.get("cap_first") if first else None) or p.get("cap")
    if cap:
        limits["상품 한도"] = cap
    if key == "bank" and (regulated or capital):
        # 6·27 대책: 수도권·규제지역 주담대 최대 6억. 10·15 대책: 규제지역 15억 초과 4억, 25억 초과 2억
        limits["수도권·규제 한도"] = 2e8 if (regulated and price > 25e8) else 4e8 if (regulated and price > 15e8) else 6e8
    years = int(p["years"])
    if p.get("dsr"):
        stress = float(prof.get("stress", {}).get("capital" if capital else "local", 0))
        room = income * float(prof.get("dsr") or 0.4) - existing_annual
        limits["DSR"] = principal_for(room / 12, rate + stress, years)
    else:
        room = income * float(p.get("dti", 0.6)) - existing_annual
        limits["DTI"] = principal_for(room / 12, rate, years)
    amt = max(0.0, min(limits.values()))
    binding = min(limits, key=limits.get)
    return {"key": key, "name": p["name"], "amount": round(amt), "rate": rate, "years": years,
            "monthly": round(payment(amt, rate, years)), "binding": binding,
            "limits": {k: round(max(v, 0)) for k, v in limits.items()}}


def plan(price: float, area: float | None, prof: dict, cash: float, regulated: bool, capital: bool,
         existing_annual: float) -> dict:
    """그 가격의 집에 대해 상품별로 필요한 현금과 가능 여부. best = 부족액이 가장 작은 상품."""
    c = costs(price, area, bool(prof.get("first_home")))
    opts = []
    for key in prof.get("products") or list(PRODUCTS):
        lim = loan_limit(key, price, prof, regulated, capital, existing_annual)
        if not lim:
            continue
        need = price + c["total"] - lim["amount"]
        opts.append({**lim, "need_cash": round(need), "short": round(max(0.0, need - cash)), "ok": need <= cash})
    opts.sort(key=lambda o: (o["short"], o["monthly"]))
    return {"price": round(price), "costs": c, "options": opts, "best": opts[0] if opts else None,
            "ok": bool(opts and opts[0]["ok"])}


def max_price(prof: dict, cash: float, regulated: bool, capital: bool, existing_annual: float,
              area: float | None = 84.9) -> dict:
    """살 수 있는 가장 비싼 가격 (이분 탐색, 100만 원 단위). 상품마다 따로, 그중 최대."""
    out = {}
    for key in prof.get("products") or list(PRODUCTS):
        p1 = {**prof, "products": [key]}
        lo, hi = 0.0, 100e8
        if not plan(1e7, area, p1, cash, regulated, capital, existing_annual)["ok"]:
            out[key] = None
            continue
        for _ in range(40):
            mid = (lo + hi) / 2
            if plan(mid, area, p1, cash, regulated, capital, existing_annual)["ok"]:
                lo = mid
            else:
                hi = mid
            if hi - lo < 1e6:
                break
        res = plan(lo, area, p1, cash, regulated, capital, existing_annual)
        out[key] = {"price": round(lo / 1e6) * 1e6, "loan": res["best"]["amount"] if res["best"] else 0,
                    "monthly": res["best"]["monthly"] if res["best"] else 0, "binding": res["best"]["binding"] if res["best"] else None,
                    "name": PRODUCTS[key]["name"]}
    best = max((v for v in out.values() if v), key=lambda v: v["price"], default=None)
    return {"by_product": out, "best": best}


# ---- 지역 단지 ------------------------------------------------------------------
_CACHE: dict[tuple, tuple[float, list[dict]]] = {}
CACHE_SEC = 3600


async def region_deals(client, lawd_cd: str, months: int) -> list[dict]:
    k = (lawd_cd, months, type(client).__name__)
    hit = _CACHE.get(k)
    if hit and time.time() - hit[0] < CACHE_SEC:
        return hit[1]
    out = []
    for ymd in R.month_list(months):
        out += [d for d in await client.deals(lawd_cd, ymd) if not d["cancelled"]]
    _CACHE[k] = (time.time(), out)
    return out


def group_complexes(deals: list[dict], recent: int = 5) -> list[dict]:
    """(단지, 법정동, 전용면적) 별 최근 n건 중앙값."""
    g: dict[tuple, list[dict]] = {}
    for d in deals:
        g.setdefault((d["apt_name"], d["umd_nm"], round(d["area"], 1)), []).append(d)
    out = []
    for (apt, umd, area), xs in g.items():
        xs.sort(key=lambda d: d["date"], reverse=True)
        top = xs[:recent]
        out.append({"apt_name": apt, "umd_nm": umd, "area": area, "count": len(xs),
                    "median": int(statistics.median(d["price"] for d in top)),
                    "last_price": xs[0]["price"], "last_date": xs[0]["date"],
                    "build_year": xs[0].get("build_year") or "",
                    "pyeong": round(area / 3.3058, 1)})
    return out


def compare_listing(listing: dict, deals: list[dict]) -> dict:
    """관심 매물 호가 vs 같은 단지·비슷한 면적 최근 실거래."""
    m = R.match(deals, listing["apt_name"], float(listing["area"]), float(listing.get("area_tol") or 3),
                listing.get("umd_nm") or None)
    recent = m[:5]
    med = int(statistics.median(d["price"] for d in recent)) if recent else None
    ask = float(listing["ask_price"])
    return {"deals": m[:10], "median": med, "premium": (ask / med - 1) if med else None,
            "high": max((d["price"] for d in m), default=None), "count": len(m)}


def today_str() -> str:
    return date.today().isoformat()
