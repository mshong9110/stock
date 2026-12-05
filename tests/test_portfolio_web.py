from decimal import Decimal

import httpx
from fastapi.testclient import TestClient

from msa.assets.models import AssetClass, Position
from msa.broker.toss.adapter import TossBroker
from msa.config import Settings
from msa.portfolio.service import PortfolioService
from msa.portfolio.store import SnapshotStore
from msa.web.app import create_app
from tests.conftest import token_route


def P(source, cls, sym, cur, value, cost=None):
    return Position(source=source, asset_class=cls, symbol=sym, name=sym, currency=cur,
                    value=Decimal(value), cost=Decimal(cost) if cost is not None else None)


class Src:
    def __init__(self, name, items=None, fail=None):
        self.name, self.label, self.items, self.fail = name, name.upper(), items or [], fail

    async def positions(self):
        if self.fail:
            raise RuntimeError(self.fail)
        return self.items


async def fx1500():
    return Decimal(1500)


async def test_multi_source_krw_and_buckets():
    svc = PortfolioService(
        [
            Src("toss", [P("toss", AssetClass.STOCK_KR, "005930", "KRW", 700000, 600000),
                         P("toss", AssetClass.STOCK_US, "AAPL", "USD", 500, 400)]),
            Src("upbit", [P("upbit", AssetClass.CRYPTO, "BTC", "KRW", 1000000, 1200000)]),
            Src("manual", [P("manual", AssetClass.REAL_ESTATE, "M1", "KRW", 800000000)]),  # 원금 미입력
        ],
        fx1500,
    )
    v = await svc.build()
    assert v.total_value_krw == Decimal(700000 + 750000 + 1000000 + 800000000)
    assert v.total_cost_krw == Decimal(600000 + 600000 + 1200000)  # 원금 모르는 부동산 제외
    assert v.total_pl_krw == Decimal(100000 + 150000 - 200000)
    assert [b.key for b in v.by_class] == ["STOCK_KR", "STOCK_US", "CRYPTO", "REAL_ESTATE"]
    assert v.positions[0].symbol == "M1" and v.positions[0].pl_krw is None
    assert abs(sum(b.weight for b in v.by_source) - 1) <= Decimal("0.0003")  # 반올림 오차


async def test_failed_source_is_isolated():
    v = await PortfolioService(
        [Src("toss", fail="403 ip-not-allowed"), Src("upbit", [P("upbit", AssetClass.CRYPTO, "ETH", "KRW", 100, 50)])], fx1500
    ).build()
    assert v.total_value_krw == Decimal(100)
    assert [s.ok for s in v.sources] == [False, True] and "ip-not-allowed" in v.sources[0].error


async def test_missing_fx_warns():
    async def nofx():
        return None

    v = await PortfolioService([Src("m", [P("m", AssetClass.OTHER, "X", "USD", 10)])], nofx).build()
    assert v.total_value_krw == 0 and v.warnings


async def test_store_upserts_per_day(tmp_path):
    v = await PortfolioService([Src("m", [P("m", AssetClass.CASH, "C", "KRW", 1000, 1000)])], fx1500).build()
    s = SnapshotStore(tmp_path / "db.sqlite3")
    s.save(v)
    s.save(v)
    h = s.history()
    assert len(h) == 1 and h[0]["total_value_krw"] == 1000 and h[0]["by_class"] == {"CASH": 1000.0}


async def test_toss_fx_uses_mid_rate(mock, client):
    token_route(mock)
    r = mock.get("/api/v1/exchange-rate").mock(
        return_value=httpx.Response(200, json={"result": {"rate": "1412.3", "midRate": "1398.5"}})
    )
    assert await TossBroker(client()).get_usd_krw() == Decimal("1398.5")
    assert r.calls[0].request.url.params["baseCurrency"] == "USD"


def _app(tmp_path, **kw):
    return TestClient(create_app(Settings(MSA_DATA_DIR=tmp_path, **kw)))


def test_web_mock_mode(tmp_path):
    with _app(tmp_path, MSA_MOCK=True) as c:
        st = c.get("/api/status").json()
        assert st["mock"] is True and st["trading_enabled"] is False
        assert [s["name"] for s in st["sources"]] == ["toss", "upbit", "manual"]
        p = c.get("/api/portfolio").json()
        classes = {b["key"] for b in p["by_class"]}
        assert {"STOCK_KR", "STOCK_US", "CRYPTO", "REAL_ESTATE", "CASH", "OTHER"} <= classes
        assert all(s["ok"] for s in p["sources"])
        assert len(c.get("/api/history").json()) >= 1  # 모의 모드는 예시 과거 스냅샷 포함
        assert "MS 자산 비서" in c.get("/").text
    assert (tmp_path / "msa-mock.sqlite3").exists() and not (tmp_path / "msa.sqlite3").exists()


def test_manual_crud_and_csrf_header(tmp_path):
    with _app(tmp_path) as c:  # 연동 키 없음 → 직접 입력만
        body = {"asset_class": "REAL_ESTATE", "name": "집", "value": "500000000", "cost": "400000000"}
        assert c.post("/api/manual-assets", json=body).status_code == 403  # X-MSA 헤더 없음
        h = {"X-MSA": "1"}
        a = c.post("/api/manual-assets", json=body, headers=h).json()
        p = c.get("/api/portfolio").json()
        assert float(p["total_value_krw"]) == 500000000 and float(p["total_pl_rate"]) == 0.25
        body["value"] = "550000000"
        assert c.put(f"/api/manual-assets/{a['id']}", json=body, headers=h).status_code == 200
        assert float(c.get("/api/portfolio").json()["total_value_krw"]) == 550000000  # 캐시 무효화
        assert c.post("/api/manual-assets", json={**body, "value": "-1"}, headers=h).status_code == 422
        assert c.delete(f"/api/manual-assets/{a['id']}", headers=h).status_code == 200
        assert c.get("/api/manual-assets").json() == []


def test_rejects_foreign_host_header(tmp_path):
    with _app(tmp_path, MSA_MOCK=True) as c:
        assert c.get("/api/status", headers={"host": "evil.example"}).status_code == 400
