from decimal import Decimal

import httpx
import pytest

from msa.broker.models import OrderRequest, OrderType, Side
from msa.broker.toss.adapter import TossBroker
from msa.config import Settings
from msa.gateway import BrokerGateway, TradingDisabledError
from tests.conftest import token_route

HOLDINGS = {
    "result": {
        "totalPurchaseAmount": {"krw": "1000000", "usd": "1500.5"},
        "items": [
            {
                "symbol": "AAPL",
                "name": "애플",
                "marketCountry": "US",
                "currency": "USD",
                "quantity": "3.5",
                "lastPrice": "230.1",
                "averagePurchasePrice": "200",
                "marketValue": {"amount": "805.35"},
                "profitLoss": {"amount": "105.35", "rate": "0.1505"},
            }
        ],
    }
}


async def test_portfolio_parsing_and_account_autoselect(mock, client):
    token_route(mock)
    mock.get("/api/v1/accounts").mock(
        return_value=httpx.Response(200, json={"result": [{"accountSeq": 9, "accountType": "BROKERAGE"}]})
    )
    hr = mock.get("/api/v1/holdings").mock(return_value=httpx.Response(200, json=HOLDINGS))
    b = TossBroker(client())
    p = await b.get_portfolio()
    assert hr.calls[0].request.headers["X-Tossinvest-Account"] == "9"
    assert p.purchase_usd == Decimal("1500.5")
    h = p.holdings[0]
    assert (h.symbol, h.quantity, h.profit_rate, h.market) == ("AAPL", Decimal("3.5"), Decimal("0.1505"), "US")


async def test_gateway_blocks_orders_by_default(mock, client):
    orr = mock.post("/api/v1/orders")
    gw = BrokerGateway(TossBroker(client()), Settings(MSA_TRADING_ENABLED=False))
    with pytest.raises(TradingDisabledError):
        await gw.place_order(OrderRequest(symbol="005930", side=Side.BUY, order_type=OrderType.MARKET, quantity=Decimal(1)))
    assert orr.call_count == 0
