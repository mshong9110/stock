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


def test_fifty_strategies_with_unique_keys():
    from msa.sim.strategies import GROUPS

    assert len(STRATEGIES) == 50 and len(BY_KEY) == 50
    assert all(s.group in GROUPS for s in STRATEGIES)
    assert any(s.schedule == "daily" for s in STRATEGIES)


def test_indicators_do_not_use_future_bars():
    """지표를 전체 데이터로 계산한 값과 그날까지만 잘라 계산한 값이 같아야 합니다."""
    rows = synthetic("SPY", date(2015, 1, 1), date(2016, 6, 30))
    fx = synthetic(FX, date(2015, 1, 1), date(2016, 6, 30))
    full = E.build_panel({"SPY": rows}, fx)
    i = 250
    cut = E.build_panel({"SPY": rows[: i + 1]}, fx)
    a, b = E.Ctx(full, i), E.Ctx(cut, i)
    for name, args, part in [("sma", (20,), None), ("ema", (12,), None), ("rsi", (2,), None), ("rsi", (14,), None),
                             ("bb", (20, 2), 0), ("macd", (12, 26, 9), 2), ("wr", (14,), None),
                             ("hh", (20,), None), ("ll", (20,), None)]:
        assert a.ind("SPY", name, *args, part=part) == pytest.approx(b.ind("SPY", name, *args, part=part)), name


class _FakeBlock:
    type = "text"

    def __init__(self, text):
        self.text = text


class _FakeResp:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]
        self.stop_reason = "end_turn"
        self.model = "claude-opus-5-5"
        self.usage = type("U", (), {"input_tokens": 10, "output_tokens": 5})()


class _FakeClient:
    def __init__(self, data):
        import json

        self.calls = []
        outer = self

        class _M:
            async def create(self, **kw):
                outer.calls.append(kw)
                return _FakeResp(json.dumps(data))

        self.beta = type("B", (), {"messages": _M()})()


def test_ai_strategy_paper_only_and_follows_saved_decisions(tmp_path):
    import asyncio

    from msa.sim import ai as AI
    from msa.sim.service import SimService

    sv = SimService(tmp_path / "s.sqlite3", lambda: None, mock=True)
    asyncio.run(sv.updater.run())
    assert AI.AI_KEY not in BY_KEY  # 백테스트 목록에는 없음
    data = {"summary": "테스트", "picks": [
        {"symbol": "SPY", "weight": 0.9, "reason": "a"}, {"symbol": "TQQQ", "weight": 0.5, "reason": "레버리지는 후보 아님"},
        {"symbol": "GLD", "weight": 0.6, "reason": "b"}]}
    fake = _FakeClient(data)
    out = asyncio.run(sv.ai_decide(fake, "claude-opus-5-5"))
    kw = fake.calls[0]
    assert kw["fallbacks"] == "default" and kw["thinking"] == {"type": "adaptive"}
    assert "TQQQ" not in kw["output_config"]["format"]["schema"]["properties"]["picks"]["items"]["properties"]["symbol"]["enum"]
    d = out["decision"]
    assert [x["symbol"] for x in d["picks"]] == ["SPY", "GLD"]
    assert sum(x["weight"] for x in d["picks"]) == pytest.approx(1.0)  # 합이 1을 넘으면 줄임
    # 같은 달에는 다시 묻지 않음
    assert asyncio.run(sv.ai_decide(fake, "m"))["skipped"] and len(fake.calls) == 1
    # 저장된 판단을 따르는 전략: 판단일 전에는 현금, 이후 그 비중
    s = AI.strategy(sv.store.ai_list())
    p = sv._panel(date.today() - timedelta(days=500))
    i = p.dates.index(date.fromisoformat(d["date"]))
    assert s.decide(E.Ctx(p, i - 1), 0) == {}
    assert s.decide(E.Ctx(p, i), 0) == {"SPY": pytest.approx(0.9 / 1.5), "GLD": pytest.approx(0.6 / 1.5)}
    ids = sv.paper_create([AI.AI_KEY])
    assert sv.paper()["accounts"][0]["name"].startswith("AI")
    assert ids


def test_ai_decide_needs_key(tmp_path):
    app = create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True), background=False)
    with TestClient(app) as c:
        st = c.get("/api/sim/ai").json()
        assert st["has_key"] is False and st["decisions"] == []
        r = c.post("/api/sim/ai/decide", headers={"X-MSA": "1"})
        assert r.status_code == 409 and "키" in r.json()["detail"]
        meta = c.get("/api/sim/meta").json()
        ai = [s for s in meta["strategies"] if s["key"] == "ai_claude"]
        assert ai and ai[0]["paper_only"]


# ---- 수식 전략 (최적화 실험) ----
def _fx_panel(end):
    syms = ["SPY", "IEF", "QQQ", "069500", "114260", "BIL", "XLK", "XLF", "XLE"]
    raw = {s: synthetic(s, date(2007, 1, 1), end) for s in syms}
    return E.build_panel(raw, synthetic(FX, date(2007, 1, 1), end))


def test_formula_has_fifty_and_features_are_causal():
    from msa.sim import formula as FM

    assert len(FM.ALL_KEYS) == 50 and len({FM.strategy_key(f.key, o) for f, o in FM.ALL_KEYS}) == 50
    c = __import__("numpy").array([x[4] for x in synthetic("SPY", date(2010, 1, 1), date(2012, 12, 31))])
    full, cut = FM.features_of(c), FM.features_of(c[:400])
    for k in FM.FEATURES:
        a, b = full[k][:400], cut[k]
        assert ((a == b) | (__import__("numpy").isnan(a) & __import__("numpy").isnan(b))).all(), k


def test_formula_walk_forward_uses_only_past_data():
    """연도 Y 의 계수는 Y 이전 데이터만으로 정해져야 합니다: 미래가 잘린 데이터로 맞춰도 같은 계수."""
    from msa.sim import formula as FM

    full, cut = _fx_panel(date(2016, 6, 30)), _fx_panel(date(2014, 12, 31))
    only = [("spy_all", "sharpe"), ("sector_rank", "cagr")]
    a = FM.fit_all(full, [2015], n_random=12, n_local=6, only=only)
    b = FM.fit_all(cut, [2015], n_random=12, n_local=6, only=only)
    assert a == b
    # 비중 행렬도 그날까지의 데이터로만: 잘린 데이터와 겹치는 날짜는 같은 값
    lab_f, lab_c = FM.Lab(full), FM.Lab(cut)
    for fam_key, obj in only:
        f, _ = FM.by_key(FM.strategy_key(fam_key, obj))
        prm = a[FM.strategy_key(fam_key, obj)]["2015"]
        wf, wc = FM.Prepared(lab_f, f).weights(prm), FM.Prepared(lab_c, f).weights(prm)
        n = len(cut.dates) - 1  # 잘린 데이터의 마지막 달은 '월말'인지 알 수 없어 제외
        n = max(i for i in range(n) if cut.dates[i].month != cut.dates[-1].month)
        assert (wf[:n] == wc[:n]).all()


def test_formula_fast_evaluator_matches_engine():
    import numpy as np

    from msa.sim import formula as FM

    p = _fx_panel(date(2016, 12, 31))
    lab = FM.Lab(p)
    f, o = FM.by_key("fx_spy_trend_cagr")
    pr = FM.Prepared(lab, f)
    prm = {"w": [1.0, 0.5, 0.2, 0.0], "b": 0.1, "h": 0.2}
    W = pr.weights(prm)
    i0 = lab.idx(date(2012, 1, 1))
    W2 = W.copy(); W2[:i0] = 0
    fast = np.prod(1 + pr.port(W2)[i0:-2])
    res = E.run(p, FM.as_strategy("t", "t", "", pr.syms, W), i0, 1e7)
    assert res.equity[-1] / 1e7 == pytest.approx(fast, rel=0.01)
    assert "점수 =" in FM.equation(f, prm)


def test_formula_api_in_mock_mode(tmp_path, monkeypatch):
    from msa.sim import formula as FM

    monkeypatch.setattr(FM, "N_RANDOM", 3)
    monkeypatch.setattr(FM, "N_LOCAL", 1)
    app = create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True), background=False)
    with TestClient(app) as c:
        h = {"X-MSA": "1"}
        assert c.get("/api/sim/formula").status_code == 409  # 시세 받기 전
        c.post("/api/sim/data/update", headers=h)
        for _ in range(100):
            if c.get("/api/sim/data").json()["ready"] and not c.get("/api/sim/data").json()["update"]["running"]:
                break
            time.sleep(0.1)
        assert c.get("/api/sim/formula").json()["ready"] is False
        assert c.post("/api/sim/formula/fit").status_code == 403
        c.post("/api/sim/formula/fit", headers=h)
        for _ in range(600):
            d = c.get("/api/sim/formula").json()
            if d["ready"] and not d["status"]["running"]:
                break
            time.sleep(0.2)
        assert d["ready"] and len(d["strategies"]) == 50 and not d["status"]["error"]
        s = d["strategies"][0]
        assert {"metrics", "hindsight", "equation", "history", "stability", "series_hindsight"} <= set(s)
        assert s["history"][0]["year"] == FM.FIRST_TEST_YEAR
