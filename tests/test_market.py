import re
from datetime import date, timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from msa.config import Settings
from msa.market import data as D
from msa.market.briefing import FEEDS, INDICATORS, BriefingService, dual_momentum, make_summary
from msa.settings_store import SettingsStore, SettingsUpdate
from msa.web.app import create_app

H = {"X-MSA": "1"}


def test_parse_fred_csv_skips_missing():
    s = D.parse_fred_csv("observation_date,DGS10\n2026-11-27,4.10\n2026-11-28,.\n2026-12-01,\n2026-12-02,4.05\n")
    assert s.points == [(date(2026, 11, 27), 4.10), (date(2026, 12, 2), 4.05)]
    assert s.value_ago(3) == 4.10


def test_parse_feed_rss_and_atom_filters_unsafe_links():
    rss = """<?xml version="1.0"?><rss><channel>
      <item><title>통화정책방향 결정</title><link>https://www.bok.or.kr/a</link>
        <pubDate>Thu, 27 Nov 2026 10:00:00 +0900</pubDate><description>&lt;p&gt;기준금리를 &lt;b&gt;동결&lt;/b&gt;&lt;/p&gt;</description></item>
      <item><title>나쁜 링크</title><link>javascript:alert(1)</link><pubDate>2026-11-01</pubDate></item>
    </channel></rss>"""
    items = D.parse_feed(rss)
    assert items[0] == {"title": "통화정책방향 결정", "link": "https://www.bok.or.kr/a", "date": "2026-11-27", "summary": "기준금리를 동결"}
    assert items[1]["link"] is None and items[1]["date"] == "2026-11-01"
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>FOMC statement</title>
      <link href="https://www.federalreserve.gov/x.htm"/><updated>2026-12-10T14:00:00Z</updated><summary>Rates</summary></entry></feed>"""
    assert D.parse_feed(atom)[0]["link"] == "https://www.federalreserve.gov/x.htm"
    with pytest.raises(ValueError):
        D.parse_feed('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>')


def test_parse_toss_candles_and_ecos():
    pts, nxt, cur = D.parse_toss_candles({"candles": [
        {"timestamp": "2026-12-04T00:00:00+09:00", "closePrice": "34500", "currency": "KRW"},
        {"timestamp": "2026-12-03T00:00:00+09:00", "closePrice": "34000"}], "nextBefore": "2026-12-02T00:00:00+09:00"})
    assert [(b[0], b[4]) for b in pts] == [(date(2026, 12, 4), 34500.0), (date(2026, 12, 3), 34000.0)] and nxt and cur == "KRW"
    s = D.parse_ecos({"StatisticSearch": {"row": [{"TIME": "202611", "DATA_VALUE": "2.50"}, {"TIME": "202610", "DATA_VALUE": "2.50"}]}})
    assert s.last == (date(2026, 11, 1), 2.5)
    with pytest.raises(ValueError):
        D.parse_ecos({"RESULT": {"CODE": "INFO-100", "MESSAGE": "인증키가 유효하지 않습니다."}})


def test_dual_momentum_and_summary_rules():
    e = lambda s, n, r: {"symbol": s, "name": n, "r12m": r, "above_ma": r > 0}  # noqa: E731
    etfs = [e("SPY", "미국", 0.12), e("EFA", "선진국", 0.08), e("IEF", "채권", 0.01)]
    assert dual_momentum(etfs, 4.0)["pick"] == "SPY"
    assert dual_momentum([e("SPY", "미국", 0.02), e("EFA", "선진국", 0.01), e("IEF", "채권", 0.0)], 4.0)["pick"] == "IEF"
    assert dual_momentum(etfs[:1], 4.0) is None
    s = make_summary({"t10y2y": {"value": -0.3}, "vix": {"value": 35.0}}, etfs)
    assert s[0]["tone"] == "bad" and "역전" in s[0]["text"] and "공포" in s[1]["text"]


class FakeToss:
    def __init__(self):
        self.calls = []

    async def request(self, method, path, params=None):
        self.calls.append((path, params))
        today = date.today()
        base = 4.0 if "market-indicators" in path else 100.0
        rows = [{"timestamp": (today - timedelta(days=i)).isoformat() + "T00:00:00+09:00",
                 "closePrice": str(base + (300 - i) * 0.1), "currency": "USD"} for i in range(200)]
        return {"candles": rows, "nextBefore": None}


async def test_build_with_mocked_sources(tmp_path):
    today = date.today()
    csv = "observation_date,X\n" + "".join(f"{today - timedelta(days=i)},{3 + i * 0.001:.3f}\n" for i in range(800, -1, -1))
    upbit = [{"candle_date_time_kst": f"{today - timedelta(days=i)}T09:00:00", "candle_date_time_utc": f"{today - timedelta(days=i)}T00:00:00",
              "trade_price": 1000 + i} for i in range(200)]
    rss = "<rss><channel><item><title>보도자료</title><link>https://example.org/1</link><pubDate>2026-12-01</pubDate></item></channel></rss>"
    s = Settings(MSA_DATA_DIR=tmp_path, MSA_WATCHLIST="SPY,069500,BTC", ECOS_API_KEY="ABCDEF123456")
    with respx.mock(assert_all_called=False) as m:
        m.get(D.FRED_CSV).mock(return_value=httpx.Response(200, text=csv))
        m.get(url__startswith="https://api.upbit.com/v1/candles/days").mock(return_value=httpx.Response(200, json=upbit))
        m.get(url__regex=re.compile(r"https://ecos\.bok\.or\.kr/api/StatisticSearch/ABCDEF123456/json/kr/1/1000/722Y001/M/\d{6}/\d{6}/0101000")).mock(
            return_value=httpx.Response(200, json={"StatisticSearch": {"row": [{"TIME": "202611", "DATA_VALUE": "2.50"}]}}))
        for _, _, url in FEEDS:
            m.get(url).mock(return_value=httpx.Response(200, text=rss))
        toss = FakeToss()
        b = await BriefingService(s, lambda: toss).get()
    keys = {x["key"] for g in b["indicators"] for x in g["items"]}
    assert keys == {i.key for i in INDICATORS}, b["errors"]
    etf = {e["symbol"]: e for e in b["etfs"]}
    assert etf["SPY"]["source"] == "토스증권" and etf["SPY"]["above_ma"] is True
    assert etf["BTC"]["source"] == "업비트" and etf["BTC"]["currency"] == "KRW"
    assert all(r["items"][0]["title"] == "보도자료" for r in b["reports"])
    assert b["summary"] and not b["errors"] and b["notes"] == []
    assert ("/api/v1/market-indicators/KOSPI/candles", {"interval": "1d", "count": 200}) in toss.calls


async def test_build_without_toss_degrades_gracefully(tmp_path):
    s = Settings(MSA_DATA_DIR=tmp_path, MSA_WATCHLIST="SPY")
    with respx.mock(assert_all_called=False) as m:
        m.route().mock(return_value=httpx.Response(503))
        b = await BriefingService(s, lambda: None).get()
    assert b["etfs"][0]["error"] == "토스증권 연동 필요"
    assert b["errors"] and all(r["error"] for r in b["reports"]) and len(b["notes"]) == 2


def test_briefing_api_mock_and_watchlist_settings(tmp_path):
    with TestClient(create_app(Settings(MSA_DATA_DIR=tmp_path, MSA_MOCK=True))) as c:
        b = c.get("/api/briefing").json()
        assert b["mock"] and b["summary"] and len(b["etfs"]) == 12 and b["dual_momentum"]
        assert c.put("/api/settings", json={"briefing_watchlist": "spy, btc"}, headers=H).json()["briefing_watchlist"]["value"] == "SPY,BTC"
        assert [e["symbol"] for e in c.get("/api/briefing").json()["etfs"]] == ["SPY", "BTC"]
        assert c.put("/api/settings", json={"briefing_watchlist": "<script>"}, headers=H).status_code == 422
        r = c.put("/api/settings", json={"ecos_api_key": "SECRETECOSKEY9999"}, headers=H)
        assert "SECRETECOS" not in r.text and r.json()["ecos_api_key"]["set"]
        assert c.put("/api/settings", json={"ecos_api_key": "bad/key"}, headers=H).status_code == 422


def test_store_keeps_new_fields(tmp_path):
    st = SettingsStore(tmp_path / "s.json")
    st.save(SettingsUpdate(ecos_api_key="KEY12345678", briefing_watchlist="QQQ"))
    s = st.merged(Settings(MSA_DATA_DIR=tmp_path))
    assert s.ecos_api_key.get_secret_value() == "KEY12345678" and s.briefing_watchlist == "QQQ"
