from decimal import Decimal

import httpx
from fastapi.testclient import TestClient

from msa.broker.models import Holding, PortfolioSnapshot
from msa.broker.toss.adapter import TossBroker
from msa.config import Settings
from msa.gateway import BrokerGateway
from msa.portfolio.service import PortfolioService
from msa.portfolio.store import SnapshotStore
from msa.web.app import create_app
from tests.conftest import token_route


class FixedBroker:
    name = "fixed"

    async def get_portfolio(self):
        return PortfolioSnapshot(
            holdings=[
                Holding(symbol="005930", name="삼성전자", market="KR", currency="KRW", quantity=Decimal(10),
                        last_price=Decimal(70000), avg_price=Decimal(60000), market_value=Decimal(700000),
                        profit_loss=None, profit_rate=None),
                Holding(symbol="AAPL", name="애플", market="US", currency="USD", quantity=Decimal(2),
                        last_price=Decimal(250), avg_price=Decimal(200), market_value=None,
                        profit_loss=None, profit_rate=None),
            ]
        )

    async def get_usd_krw(self):
        return Decimal(1500)

    async def aclose(self):
        pass


def _settings(tmp_path, **kw):
    return Settings(MSA_DATA_DIR=tmp_path, **kw)


async def test_krw_conversion_and_weights(tmp_path):
    v = await PortfolioService(BrokerGateway(FixedBroker(), _settings(tmp_path))).build()
    # KR 700,000 + US 2*250*1500 = 750,000 → 1,450,000
    assert v.total_value_krw == Decimal(1450000)
    assert v.total_cost_krw == Decimal(600000 + 2 * 200 * 1500)
    aapl = next(p for p in v.positions if p.symbol == "AAPL")
    assert aapl.value_krw == Decimal(750000) and aapl.pl_rate == Decimal("0.2500")
    assert v.positions[0].symbol == "AAPL"  # 평가금액 내림차순
    assert sum(b.weight for b in v.by_market) == Decimal("1.0000")


async def test_store_upserts_per_day(tmp_path):
    v = await PortfolioService(BrokerGateway(FixedBroker(), _settings(tmp_path))).build()
    s = SnapshotStore(tmp_path / "db.sqlite3")
    s.save(v)
    s.save(v)
    h = s.history("fixed")
    assert len(h) == 1 and h[0]["total_value_krw"] == 1450000


async def test_toss_fx_uses_mid_rate(mock, client):
    token_route(mock)
    r = mock.get("/api/v1/exchange-rate").mock(
        return_value=httpx.Response(200, json={"result": {"rate": "1412.3", "midRate": "1398.5"}})
    )
    assert await TossBroker(client()).get_usd_krw() == Decimal("1398.5")
    assert r.calls[0].request.url.params["baseCurrency"] == "USD"


def test_web_endpoints_mock_mode(tmp_path):
    s = _settings(tmp_path, MSA_MOCK=True)
    from msa.gateway import build_gateway

    with TestClient(create_app(s, build_gateway(s))) as c:
        st = c.get("/api/status").json()
        assert st["mock"] is True and st["trading_enabled"] is False
        p = c.get("/api/portfolio").json()
        assert len(p["positions"]) == 6 and float(p["usd_krw"]) == 1400
        assert len(c.get("/api/history").json()) == 1
        assert "MS 주식 비서" in c.get("/").text
        assert c.get("/static/app.js").status_code == 200


def test_rejects_foreign_host_header(tmp_path):
    s = _settings(tmp_path, MSA_MOCK=True)
    from msa.gateway import build_gateway

    with TestClient(create_app(s, build_gateway(s))) as c:
        assert c.get("/api/status", headers={"host": "evil.example"}).status_code == 400
