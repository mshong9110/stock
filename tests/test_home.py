import pytest
from fastapi.testclient import TestClient

from msa.config import Settings
from msa.web.app import create_app
from msa.wealth import home as H

BASE = {**H.DEFAULT_PROFILE, "income": 80_000_000, "first_home": False, "newlywed": False}


def test_acquisition_tax_brackets():
    assert H.acquisition_tax(5e8, 84, False) == pytest.approx(5e8 * 0.01 * 1.1)
    assert H.acquisition_tax(7.5e8, 84, False) == pytest.approx(7.5e8 * 0.02 * 1.1)  # 6~9억 사이 2%
    assert H.acquisition_tax(10e8, 100, False) == pytest.approx(10e8 * 0.03 * 1.1 + 10e8 * 0.002)
    assert H.acquisition_tax(5e8, 84, True) == pytest.approx(5e8 * 0.011 - 2_000_000)


def test_payment_roundtrip():
    m = H.payment(3e8, 4.0, 30)
    assert m == pytest.approx(1_432_246, rel=1e-3)
    assert H.principal_for(m, 4.0, 30) == pytest.approx(3e8)


def test_regulated_bank_loan_caps_and_ltv():
    lim = H.loan_limit("bank", 20e8, {**BASE, "income": 1e9}, regulated=True, capital=True, existing_annual=0)
    assert lim["amount"] == 4e8 and lim["binding"] == "수도권·규제 한도"  # 15~25억은 4억
    lim = H.loan_limit("bank", 8e8, {**BASE, "income": 1e9}, regulated=True, capital=True, existing_annual=0)
    assert lim["amount"] == pytest.approx(8e8 * 0.40)  # 규제지역 LTV 40%
    lim = H.loan_limit("bank", 5e8, {**BASE, "income": 1e9}, regulated=False, capital=False, existing_annual=0)
    assert lim["amount"] == pytest.approx(5e8 * 0.70)


def test_dsr_binds_with_low_income():
    lim = H.loan_limit("bank", 10e8, {**BASE, "income": 40_000_000}, regulated=False, capital=True, existing_annual=0)
    assert lim["binding"] == "DSR"
    # 스트레스 금리 포함해 연 상환액이 소득의 40% 이하
    assert H.payment(lim["amount"], lim["rate"] + 3.0, lim["years"]) * 12 == pytest.approx(16_000_000, rel=1e-3)


def test_policy_loan_eligibility():
    assert H.loan_limit("didim", 6e8, BASE, False, False, 0) is None  # 5억 초과
    assert H.loan_limit("didim", 4e8, {**BASE, "income": 50_000_000}, False, False, 0)["amount"] <= 2.5e8
    assert H.loan_limit("bogeum", 5e8, {**BASE, "income": 90_000_000}, False, False, 0) is None  # 소득 초과
    assert H.loan_limit("bogeum", 5e8, {**BASE, "homeless": False}, False, False, 0) is None


def test_max_price_is_affordable_and_tight():
    prof = {**BASE, "income": 90_000_000}
    m = H.max_price(prof, 3e8, regulated=False, capital=True, existing_annual=0)
    best = m["best"]["price"]
    assert H.plan(best, 84.9, prof, 3e8, False, True, 0)["ok"]
    assert not H.plan(best + 5e6, 84.9, prof, 3e8, False, True, 0)["ok"]


def test_home_api_in_mock_mode(tmp_path):
    app = create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True), background=False)
    with TestClient(app) as c:
        h = {"X-MSA": "1"}
        s = c.get("/api/wealth/home").json()
        assert s["cash"] > 0 and "bank" in s["products"]
        assert c.put("/api/wealth/home/profile", json={"regions": [{"lawd_cd": "11680"}]}).status_code == 403
        c.put("/api/wealth/home/profile", json={"regions": [{"lawd_cd": "11680"}], "income": 100_000_000}, headers=h)
        s = c.get("/api/wealth/home").json()
        assert s["regions"][0]["regulated"] is True and s["regions"][0]["max"]["best"]
        r = c.get("/api/wealth/home/search", params={"lawd_cd": "11680"}).json()
        assert r["rows"] and {"ok", "need_cash", "monthly", "median"} <= set(r["rows"][0])
        x = c.post("/api/wealth/home/listings", headers=h, json={"lawd_cd": "11680", "apt_name": "예시래미안",
                                                                    "area": 84.97, "ask_price": 950_000_000}).json()
        ls = c.get("/api/wealth/home/listings").json()["listings"]
        assert ls[0]["compare"]["median"] and ls[0]["compare"]["premium"] is not None
        assert c.delete(f"/api/wealth/home/listings/{x['id']}", headers=h).json() == {"ok": True}


# ---- 근처 아파트 추천 -------------------------------------------------------------
def test_nearby_helpers():
    from msa.wealth import nearby as N
    from msa.wealth import realestate as R

    assert N.km((37.4979, 127.0276), (37.3947, 127.1112)) == pytest.approx(13.6, abs=0.5)  # 강남역~판교역
    assert R._road("테헤란로", "00152", "00000") == "테헤란로 152" and R._road("도곡로", "00021", "00003") == "도곡로 21-3"
    assert R._road("", "00001", "") == ""
    assert "41110" not in N.leaf_regions() and "41111" in N.leaf_regions()  # 구가 있는 시는 빼고 구만
    assert all(c in N.centroids() for c in N.leaf_regions())
    near = N.regions_near((37.4979, 127.0276), 3)
    assert "11680" in near and "11650" in near and len(near) <= N.MAX_REGIONS
    deals = [{"apt_name": "A", "umd_nm": "역삼동", "area": 84.9, "price": p, "date": d, "build_year": "2010", "apt_seq": "1"}
             for p, d in [(10e8, "2026-01-05"), (11e8, "2026-02-05"), (12e8, "2026-11-01"), (13e8, "2026-12-01")]]
    cx = N.complexes(deals, "11680")[0]
    assert cx["count"] == 4 and cx["sizes"][0]["price"] == int(11.5e8) and cx["build_year"] == 2010
    c = {**cx, "dist": 1.0, "trend": 0.1, "ppm2": 1e7}
    peers = [{"ppm2": 1.2e7, "build_year": 2012}] * 6
    s = N.score(c, peers, 3, 0.0, 2026)
    assert 0 < s["score"] <= 100 and s["parts"]["value"] > 50 and any("쌈" in w for w in s["why"])


def test_nearby_api_in_mock_mode(tmp_path):
    import time

    app = create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True), background=False)
    with TestClient(app) as c:
        h = {"X-MSA": "1"}
        c.put("/api/wealth/home/profile", json={"income": 120_000_000, "cash": 500_000_000, "repay_existing": True}, headers=h)
        assert c.post("/api/wealth/home/nearby", json={"query": "강남역"}).status_code == 403
        assert c.post("/api/wealth/home/nearby", json={"query": "강남역", "radius_km": 50}, headers=h).status_code == 422
        s = c.post("/api/wealth/home/nearby", json={"query": "강남역", "radius_km": 3}, headers=h).json()
        for _ in range(100):
            if not s["running"]:
                break
            time.sleep(0.05)
            s = c.get("/api/wealth/home/nearby").json()
        assert s["error"] is None, s
        r = s["last"]
        assert r["query"] == "강남역" and r["market"]["months"] and r["regions"]
        assert r["ok"] and all(x["dist"] <= 3 and x["ok"] for x in r["ok"])
        assert r["ok"] == sorted(r["ok"], key=lambda x: -x["score"])
        assert {"loan", "monthly", "need_cash", "price", "area"} <= set(r["ok"][0]["pick"])
