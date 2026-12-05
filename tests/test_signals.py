from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from msa.config import Settings
from msa.market import indicators as I
from msa.market.signals import SignalRules, run, trend_only
from msa.web.app import create_app

H = {"X-MSA": "1"}


def test_sma_ema_rsi_known_values():
    assert I.sma([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]
    e = I.ema([1, 2, 3, 4, 5], 3)
    assert e[:2] == [None, None] and e[2] == 2 and e[3] == pytest.approx(3) and e[4] == pytest.approx(4)
    up = I.rsi([float(i) for i in range(20)], 14)
    assert up[13] is None and up[14] == 100.0
    mixed = I.rsi([44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28], 14)
    assert mixed[14] == pytest.approx(70.46, abs=0.1)  # 와일더 원전 예제 값


def test_williams_stoch_bollinger_atr_adx_ranges():
    n = 120
    c = [100 + 10 * ((i % 20) / 20) + i * 0.1 for i in range(n)]
    h = [x + 1 for x in c]
    l = [x - 1 for x in c]
    wr = I.williams_r(h, l, c, 14)
    assert all(-100 <= v <= 0 for v in wr if v is not None)
    k, d = I.stochastic(h, l, c)
    assert all(0 <= v <= 100 for v in k if v is not None) and d[-1] is not None
    lo, mid, up = I.bollinger(c)
    assert lo[-1] < mid[-1] < up[-1]
    assert I.atr(h, l, c)[-1] > 0
    a = I.adx(h, l, c)
    assert a[-1] is not None and 0 <= a[-1] <= 100
    line, sig, hist = I.macd(c)
    assert hist[-1] == pytest.approx(line[-1] - sig[-1])


def _bars(closes):
    d0 = date(2025, 1, 1)
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        out.append((d0 + timedelta(days=i), prev, max(prev, c) * 1.005, min(prev, c) * 0.995, c))
        prev = c
    return out


def test_trend_filter_exits_on_break_and_rsi_dip_entry():
    up = [100 + i * 0.5 for i in range(260)]
    crash = [up[-1] * (1 - 0.03 * i) for i in range(1, 15)]
    r = run(_bars(up + crash), trend_only(SignalRules()))
    assert r["perf"]["trades"] >= 1 and r["holding"] is False
    assert any(m == "S" for _, m in r["chart"]["marks"])
    # 상승 추세 속 하루 급락 → RSI(2) 눌림목 매수
    dip = up + [up[-1] * 0.97]
    r2 = run(_bars(dip), SignalRules())
    assert r2["label"] == "매수 신호" and "RSI(2)" in r2["reasons"][0]
    with pytest.raises(ValueError):
        run(_bars(up[:100]), SignalRules())


def test_fee_reduces_return():
    import math
    c = [100 + i * 0.3 + 6 * math.sin(i / 3) for i in range(400)]
    a = run(_bars(c), SignalRules(fee_pct=0))["perf"]["ret"]
    b = run(_bars(c), SignalRules(fee_pct=1))["perf"]["ret"]
    assert b < a


def test_signals_api_and_rules_roundtrip(tmp_path):
    with TestClient(create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True))) as c:
        d = c.get("/api/signals").json()
        assert d["mock"] and len(d["rows"]) == 12 and d["rules"]["rsi_period"] == 2
        row = d["rows"][0]
        assert {"label", "reasons", "snapshot", "perf", "chart"} <= row.keys() and "trend_ret" in row["perf"]
        assert c.put("/api/signals/rules", json={"rsi_on": False}).status_code == 403
        assert c.put("/api/signals/rules", json={"trend_ma": 5}, headers=H).status_code == 422
        r = c.put("/api/signals/rules", json={"wr_on": True, "rsi_on": False, "macd_on": True, "adx_on": True}, headers=H).json()
        assert r["wr_on"] and not r["rsi_on"] and r["trend_ma"] == 200
        assert c.get("/api/signals/rules").json()["macd_on"] is True
        assert c.get("/api/signals").json()["rules"]["wr_on"] is True
