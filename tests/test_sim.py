import time
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from msa.config import Settings
from msa.sim import engine as E
from msa.sim.metrics import cagr, drawdown, summarize
from msa.sim.prices import synthetic
from msa.sim.strategies import BY_KEY, STRATEGIES
from msa.sim.universe import ASSETS, BY_SYMBOL, FX
from msa.web.app import create_app

D0 = date(2024, 1, 1)  # 월요일


def days(n):
    out, d = [], D0
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def fixed(w, schedule="once", no_sell=False):
    return E.Strategy("t", "t", "", "basic", schedule, lambda ctx, n: dict(w), no_sell=no_sell)


def test_executes_next_day_open_with_costs():
    ds = days(3)
    raw = {"069500": [(ds[0], 100, 100), (ds[1], 105, 110), (ds[2], 120, 121)]}
    p = E.build_panel(raw, [(ds[0], 1300, 1300)])
    r = E.run(p, fixed({"069500": 1.0}), 0, 1_000_000, costs={"KR": 0.01, "US": 0})
    # 첫날 종가로 결정 → 둘째 날 시가 105 에 체결, 비용 1%
    units = (1_000_000 / 1.01) / 105
    assert r.equity[0] == 1_000_000
    assert r.equity[1] == pytest.approx(units * 110)
    assert r.equity[2] == pytest.approx(units * 121)
    assert r.trades[0]["date"] == ds[1].isoformat()
    assert r.costs == pytest.approx(1_000_000 / 1.01 * 0.01)


def test_usd_assets_are_converted_with_that_days_fx():
    ds = days(3)
    raw = {"SPY": [(d, 10, 10) for d in ds]}
    fx = [(ds[0], 1000, 1000), (ds[2], 1200, 1200)]  # 둘째 날은 직전 환율 사용
    p = E.build_panel(raw, fx)
    assert p.close["SPY"] == [10_000, 10_000, 12_000]


def test_strategy_cannot_see_future():
    ds = days(5)
    raw = {"069500": [(d, 100 + i, 100 + i) for i, d in enumerate(ds)]}
    p = E.build_panel(raw, [(ds[0], 1, 1)])
    ctx = E.Ctx(p, 2)
    assert ctx.px("069500") == 102 and ctx.ret("069500", 2) == pytest.approx(102 / 100 - 1)
    with pytest.raises(ValueError):
        ctx.px("069500", -1)
    seen = []
    E.run(p, E.Strategy("t", "t", "", "basic", "monthly", lambda c, n: seen.append(c.today) or {}), 0, 100)
    assert all(d <= ds[-1] for d in seen)


def test_dca_only_buys():
    ds = days(60)  # 1/1 ~ 3/22: 시작일, 1월 말, 2월 말 세 번 매수
    raw = {"SPY": [(d, 100, 100) for d in ds]}
    p = E.build_panel(raw, [(ds[0], 1000, 1000)])
    r = E.run(p, BY_KEY["dca"], 0, 12_000_000, costs={"KR": 0, "US": 0})
    assert all(t["side"] == "buy" for t in r.trades)
    assert r.weights["SPY"] == pytest.approx(3 / 12, rel=0.05)  # 시작 + 월말 2번 = 3/12


def test_metrics_basic():
    assert cagr(100, 121, date(2020, 1, 1), date(2022, 1, 1)) == pytest.approx(0.1, abs=1e-3)
    dd = drawdown([100, 120, 60, 90, 130], days(5))
    assert dd["mdd"] == pytest.approx(-0.5)
    ds = days(300)
    eq = [100 * 1.001 ** i for i in range(300)]
    m = summarize(ds, eq, {"spy": [100.0] * 300})
    assert m["total_return"] > 0 and m["vs"]["spy"]["excess_cagr"] > 0 and m["mdd"] == 0


def test_all_strategies_run_on_synthetic_data():
    raw = {a.symbol: synthetic(a.symbol, date(2008, 1, 1), date(2016, 12, 31)) for a in ASSETS}
    p = E.build_panel(raw, synthetic(FX, date(2008, 1, 1), date(2016, 12, 31)))
    i0 = p.index_on_or_after(date(2010, 1, 1))
    for s in STRATEGIES:
        r = E.run(p, s, i0, 10_000_000)
        assert r.equity[0] == 10_000_000 and r.equity[-1] > 0, s.key
        assert sum(r.target.values()) <= 1 + 1e-9
        if s.group == "pick":
            eq = [k for k in r.target if BY_SYMBOL[k].kind == "equity"]
            assert len(eq) <= 3


def test_sim_never_touches_orders():
    src = Path(E.__file__).parent
    for f in src.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "place_order(" not in text and "create_order(" not in text and "msa.gateway" not in text, f.name


def test_sim_api_flow_in_mock_mode(tmp_path):
    app = create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True), background=False)
    with TestClient(app) as c:
        h = {"X-MSA": "1"}
        assert c.post("/api/sim/data/update").status_code == 403
        assert c.get("/api/sim/backtest").status_code == 409  # 시세 받기 전
        assert c.post("/api/sim/data/update", headers=h).status_code == 200
        for _ in range(100):
            d = c.get("/api/sim/data").json()
            if not d["update"]["running"] and d["ready"]:
                break
            time.sleep(0.1)
        assert d["ready"] and d["mock"] and not d["update"]["errors"]
        r = c.get("/api/sim/backtest", params={"start_year": 2012}).json()
        assert len(r["strategies"]) == len(STRATEGIES) and r["capital"] == 10_000_000
        assert {s["key"] for s in r["strategies"]} >= {"bh_spy", "bh_kospi", "mom_top"}
        ids = c.post("/api/sim/paper", json={"strategies": ["bh_spy", "mom_top"]}, headers=h).json()["ids"]
        assert len(ids) == 2
        assert c.post("/api/sim/paper", json={"strategies": ["bh_spy"]}, headers=h).json()["ids"] == []  # 같은 날 중복 없음
        accts = c.get("/api/sim/paper").json()["accounts"]
        assert [a["strategy"] for a in accts] == ["bh_spy", "mom_top"]
        assert c.post("/api/sim/paper", json={"strategies": ["nope"]}, headers=h).status_code == 422
        assert c.delete(f"/api/sim/paper/{ids[0]}", headers=h).json() == {"ok": True}
        assert len(c.get("/api/sim/paper").json()["accounts"]) == 1
