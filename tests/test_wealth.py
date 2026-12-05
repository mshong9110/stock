from datetime import date
from decimal import Decimal

import httpx
import respx
from fastapi.testclient import TestClient

from msa.assets.models import AssetClass, Position
from msa.config import Settings
from msa.portfolio.service import PortfolioService
from msa.wealth import analytics as A
from msa.wealth import realestate as R
from msa.wealth.store import Cashflow, Liability
from msa.web.app import create_app

H = {"X-MSA": "1"}
D = Decimal


class Src:
    name, label = "m", "M"

    def __init__(self, items):
        self.items = items

    async def positions(self):
        return self.items


def P(cls, value, cost=None, cur="KRW", sym="X"):
    return Position(source="m", asset_class=cls, symbol=sym, name=sym, currency=cur, value=D(value),
                    cost=D(cost) if cost is not None else None)


async def fx():
    return D(1000)


async def view(items):
    return await PortfolioService([Src(items)], fx).build()


def L(balance, rate=None, monthly=None, kind="MORTGAGE", id_=1):
    return Liability(id=id_, kind=kind, name="l", balance=D(balance), rate=rate, monthly_payment=monthly, pay_day=25,
                     updated_at="")


async def test_net_worth():
    v = await view([P(AssetClass.REAL_ESTATE, 1_000_000_000), P(AssetClass.CASH, 100_000_000)])
    s = A.net_worth(v, [L(400_000_000, D("4"), D(2_000_000)), L(1_000_000, None, D(1_000_000), "CARD", 2)])
    assert s["net_worth_krw"] == D(699_000_000)
    assert s["annual_interest_krw"] == D(16_000_000) and s["monthly_payment_krw"] == D(3_000_000)
    assert s["debt_ratio"] == D("0.3645")


def test_monthly_summary_excludes_contributions():
    daily = A.daily_series([
        {"day": "2026-01-01", "total_value_krw": 100.0, "total_cost_krw": 100.0},
        {"day": "2026-01-31", "total_value_krw": 110.0, "total_cost_krw": 100.0},
        {"day": "2026-02-28", "total_value_krw": 130.0, "total_cost_krw": 110.0},  # 10 입금 + 10 수익
    ], {"2026-01-01": 50.0})
    assert daily[-1]["liabilities_krw"] == 50.0 and daily[-1]["net_worth_krw"] == 80.0  # 직전 부채 이어 씀
    m = A.monthly_summary(daily)
    assert [x["month"] for x in m] == ["2026-01", "2026-02"]
    assert m[0]["partial"] and m[0]["gain_krw"] == 10 and m[0]["return_rate"] == 0.1
    assert m[1]["gain_krw"] == 10 and m[1]["principal_change_krw"] == 10 and abs(m[1]["return_rate"] - 10 / 110) < 1e-6


async def test_allocation_rebalance_and_buy_only():
    v = await view([P(AssetClass.STOCK_KR, 600), P(AssetClass.STOCK_US, 1, cur="USD"),  # 주식 1,600
                    P(AssetClass.CASH, 400), P(AssetClass.REAL_ESTATE, 10_000)])
    a = A.allocation(v, {"STOCK": 50, "CASH": 50, "CRYPTO": 0, "OTHER": 0}, band=5, exclude_real_estate=True,
                     extra_cash=D(1000))
    rows = {r["key"]: r for r in a["rows"]}
    assert "REAL_ESTATE" not in rows and a["total_krw"] == D(2000) and a["targets_valid"]
    assert rows["STOCK"]["adjust_krw"] == D(-600) and rows["CASH"]["adjust_krw"] == D(600)
    assert rows["STOCK"]["out_of_band"] and a["needs_rebalance"]
    # 새 돈 1,000 → 목표 3,000 중 현금 1,500 필요 (부족분 1,100), 주식은 이미 초과 → 전부 현금으로
    assert rows["CASH"]["buy_only_krw"] == D(1000) and rows["STOCK"]["buy_only_krw"] == 0


def CF(id_, kind, amount, months, tax, cur="KRW"):
    return Cashflow(id=id_, kind=kind, name=f"c{id_}", currency=cur, amount=D(amount), months=months, pay_day=31,
                    tax_kind=tax, updated_at="")


def test_calendar_and_dividend_tax():
    items = [CF(1, "DIVIDEND", 100_000, [3, 6, 9, 12], "KR_DIV"), CF(2, "DIVIDEND", 10, [2], "US_DIV", "USD"),
             CF(3, "RENT", 500_000, list(range(1, 13)), "NONE")]
    cal = A.cashflow_calendar(2026, items, [L(1, monthly=D(300_000))], D(1400))
    feb = cal["months"][1]
    assert [e["day"] for e in feb["events"] if e["flow"] == "in"] == [28, 28]  # 31일 → 2월 말일
    assert feb["income_gross_krw"] == D(514_000) and feb["debt_payment_krw"] == D(300_000)
    assert cal["annual_gross_krw"] == D(400_000 + 14_000 + 6_000_000)
    assert cal["annual_tax_krw"] == D(61_600 + 2_100)
    by = A.gross_by_tax_kind(items, D(1400))
    assert by["KR_DIV"] == D(400_000) and by["US_DIV"] == D(14_000) and by["NONE"] == D(6_000_000)


async def test_overseas_cgt():
    v = await view([P(AssetClass.STOCK_US, 5000, 1000, "USD", "AAA"), P(AssetClass.STOCK_US, 500, 1500, "USD", "BBB")])
    cal = A.cashflow_calendar(2026, [], [], D(1000))
    t = A.tax_estimate(v, cal, {}, D(1_000_000), D(25_000_000))
    o = t["overseas"]
    assert o["unrealized_krw"] == D(3_000_000) and o["tax_on_realized_krw"] == 0
    assert o["tax_if_sell_all_krw"] == D((4_000_000 - 2_500_000) * 0.22)
    assert o["tax_free_room_krw"] == D(1_500_000) and o["positions"][0]["symbol"] == "AAA"
    assert t["dividend"]["comprehensive"] and t["dividend"]["excess_krw"] == D(5_000_000)


# ---- 국토부 실거래가 ----------------------------------------------------------
XML = """<?xml version="1.0" encoding="UTF-8"?><response><header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header>
<body><items>
<item><aptNm>래미안 대치팰리스</aptNm><umdNm>대치동</umdNm><excluUseAr>84.97</excluUseAr><dealAmount>  320,000</dealAmount>
 <dealYear>2026</dealYear><dealMonth>11</dealMonth><dealDay>3</dealDay><floor>12</floor><cdealType> </cdealType></item>
<item><aptNm>래미안대치팰리스</aptNm><umdNm>대치동</umdNm><excluUseAr>84.99</excluUseAr><dealAmount>310,000</dealAmount>
 <dealYear>2026</dealYear><dealMonth>11</dealMonth><dealDay>20</dealDay><floor>5</floor><cdealType>O</cdealType></item>
<item><aptNm>래미안대치팰리스</aptNm><umdNm>대치동</umdNm><excluUseAr>114.0</excluUseAr><dealAmount>410,000</dealAmount>
 <dealYear>2026</dealYear><dealMonth>11</dealMonth><dealDay>21</dealDay><floor>5</floor></item>
<item><aptNm>은마</aptNm><umdNm>대치동</umdNm><excluUseAr>84.43</excluUseAr><dealAmount>250,000</dealAmount>
 <dealYear>2026</dealYear><dealMonth>11</dealMonth><dealDay>9</dealDay><floor>3</floor></item>
</items><numOfRows>1000</numOfRows><pageNo>1</pageNo><totalCount>4</totalCount></body></response>"""

ERR = """<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>
<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>"""


def test_parse_and_match():
    deals, total = R.parse_deals(XML)
    assert total == 4 and deals[0]["price"] == 3_200_000_000 and deals[0]["date"] == "2026-11-03"
    assert deals[1]["cancelled"] and not deals[0]["cancelled"]
    m = R.match(deals, "래미안 대치", 85, 3)
    assert [d["price"] for d in m] == [3_200_000_000]  # 해제 거래, 다른 면적, 다른 단지 제외
    assert R.estimate([{"price": 1}, {"price": 9}, {"price": 3}], 3) == D(3)


def test_parse_auth_error():
    try:
        R.parse_deals(ERR)
        raise AssertionError
    except R.MolitError as e:
        assert "등록되지 않았" in str(e)


def test_month_list():
    assert R.month_list(3, date(2026, 2, 10)) == ["202602", "202601", "202512"]
    assert "11680" in R.regions() and R.regions()["11680"].endswith("강남구")


async def test_molit_client_unquotes_key_and_pages():
    with respx.mock(assert_all_called=True) as m:
        route = m.get(R.URL).mock(return_value=httpx.Response(200, text=XML))
        c = R.MolitClient("abc%2Bdef%3D%3D")
        deals = await c.deals("11680", "202611")
        await c.aclose()
    assert len(deals) == 4
    q = route.calls[0].request.url.params
    assert q["serviceKey"] == "abc+def==" and q["LAWD_CD"] == "11680" and q["DEAL_YMD"] == "202611"


# ---- 웹 API -------------------------------------------------------------------
def _app(tmp_path, **kw):
    return TestClient(create_app(Settings(MSA_DATA_DIR=tmp_path, **kw), background=False))


def test_liabilities_cashflows_and_csrf(tmp_path):
    with _app(tmp_path) as c:
        c.post("/api/manual-assets", json={"asset_class": "CASH", "name": "예금", "value": "100000000"}, headers=H)
        body = {"kind": "MORTGAGE", "name": "주담대", "balance": "30000000", "rate": "4", "monthly_payment": "500000"}
        assert c.post("/api/wealth/liabilities", json=body).status_code == 403
        x = c.post("/api/wealth/liabilities", json=body, headers=H).json()
        s = c.get("/api/wealth/summary").json()
        assert float(s["net_worth_krw"]) == 70_000_000 and float(s["annual_interest_krw"]) == 1_200_000
        h = c.get("/api/wealth/history").json()
        assert h["daily"][-1]["liabilities_krw"] == 30_000_000 and h["monthly"][-1]["net_worth_krw"] == 70_000_000
        body["balance"] = "20000000"
        assert c.put(f"/api/wealth/liabilities/{x['id']}", json=body, headers=H).status_code == 200
        assert c.get("/api/wealth/history").json()["daily"][-1]["liabilities_krw"] == 20_000_000
        assert c.delete(f"/api/wealth/liabilities/{x['id']}", headers=H).status_code == 200

        cf = {"kind": "INTEREST", "name": "예금이자", "amount": "100000", "months": [12, 6, 6], "tax_kind": "INTEREST"}
        r = c.post("/api/wealth/cashflows", json=cf, headers=H).json()
        assert r["months"] == [6, 12]
        cal = c.get("/api/wealth/calendar?year=2026").json()
        assert cal["annual_gross_krw"] == 200_000 and cal["annual_tax_krw"] == 30_800
        assert c.post("/api/wealth/cashflows", json={**cf, "months": [13]}, headers=H).status_code == 422
        t = c.put("/api/wealth/tax/inputs", json={"realized_ytd": "3500000", "other_fin_income": "0"}, headers=H).json()
        assert t["overseas"]["tax_on_realized_krw"] == 220_000 and t["dividend"]["interest_krw"] == 200_000


def test_allocation_targets_validation(tmp_path):
    with _app(tmp_path) as c:
        c.post("/api/manual-assets", json={"asset_class": "CASH", "name": "현금", "value": "1000"}, headers=H)
        a = c.get("/api/wealth/allocation").json()
        assert a["saved"] is False
        bad = {"targets": {"STOCK": 50, "CASH": 30}, "band": 5}
        assert c.put("/api/wealth/allocation/targets", json=bad, headers=H).status_code == 422
        ok = {"targets": {"STOCK": 50, "CASH": 50, "REAL_ESTATE": 30}, "band": 5, "exclude_real_estate": True}
        a = c.put("/api/wealth/allocation/targets", json=ok, headers=H).json()
        assert a["saved"] and {r["key"]: r["adjust_krw"] for r in a["rows"]}["STOCK"] == 500
        assert c.get("/api/wealth/allocation?extra=abc").status_code == 422


def test_realestate_mock_flow(tmp_path):
    with _app(tmp_path, MSA_MOCK=True) as c:
        c.get("/api/portfolio")
        info = c.get("/api/wealth/realestate/links").json()
        assert info["mock"] and len(info["links"]) == 1  # 예시 아파트 연동
        assert len(c.get("/api/wealth/history").json()["daily"]) > 300  # 예시 과거 스냅샷
        cx = c.get("/api/wealth/realestate/complexes?lawd_cd=11680").json()
        assert any(x["apt_name"] == "예시래미안" for x in cx)
        r = c.post("/api/wealth/realestate/update", json={}, headers=H).json()["results"]
        assert r[0]["ok"]
        apt = next(a for a in c.get("/api/manual-assets").json() if a["asset_class"] == "REAL_ESTATE")
        assert float(apt["value"]) == float(r[0]["new_value"]) and "실거래가 자동" in apt["note"]
        assert c.get("/api/wealth/realestate/complexes?lawd_cd=abc").status_code == 422


def test_realestate_requires_key(tmp_path):
    with _app(tmp_path) as c:
        a = c.post("/api/manual-assets", json={"asset_class": "REAL_ESTATE", "name": "집", "value": "1"}, headers=H).json()
        cash = c.post("/api/manual-assets", json={"asset_class": "CASH", "name": "c", "value": "1"}, headers=H).json()
        link = {"manual_id": a["id"], "lawd_cd": "11680", "apt_name": "은마", "area": "84"}
        assert c.post("/api/wealth/realestate/links", json={**link, "manual_id": cash["id"]}, headers=H).status_code == 422
        assert c.post("/api/wealth/realestate/links", json=link, headers=H).status_code == 200
        r = c.post("/api/wealth/realestate/update", json={}, headers=H).json()["results"]
        assert not r[0]["ok"] and "서비스키" in r[0]["error"]
        assert c.post("/api/wealth/realestate/test", headers=H).json()["steps"][0]["ok"] is False
        assert c.put("/api/settings", json={"molit_service_key": "k" * 40}, headers=H).status_code == 200
        v = c.get("/api/settings").json()["molit_service_key"]
        assert v["set"] and "kkkkkkkkkk" not in v["value"]
