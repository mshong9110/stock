"""브로커 게이트웨이: 모든 구성요소(대시보드, 규칙 엔진, MCP)가 브로커에 접근하는 단일 창구.

- 조회는 그대로 통과
- 주문은 MSA_TRADING_ENABLED=true 이고 리스크 검사를 통과해야만 브로커로 전달
"""

from __future__ import annotations

from msa.broker.base import BrokerAdapter
from msa.broker.models import OrderRequest, PortfolioSnapshot, Quote
from msa.config import Settings


class TradingDisabledError(RuntimeError):
    pass


class BrokerGateway:
    def __init__(self, broker: BrokerAdapter, settings: Settings):
        self.broker = broker
        self.settings = settings

    async def get_quotes(self, symbols: list[str]) -> list[Quote]:
        return await self.broker.get_quotes(symbols)

    async def get_portfolio(self) -> PortfolioSnapshot:
        return await self.broker.get_portfolio()

    async def get_usd_krw(self):
        return await self.broker.get_usd_krw()

    async def place_order(self, order: OrderRequest) -> dict:
        if not self.settings.trading_enabled:
            raise TradingDisabledError(
                "실주문이 비활성화되어 있습니다(MSA_TRADING_ENABLED=false). 리스크 한도 확정 후 활성화하세요."
            )
        # TODO(3~4단계): RiskEngine.check(order) 를 여기서 강제
        raise TradingDisabledError("리스크 엔진이 아직 없어 주문을 보낼 수 없습니다.")

    async def aclose(self) -> None:
        await self.broker.aclose()


def build_gateway(settings: Settings) -> BrokerGateway:
    if settings.mock:
        from msa.broker.mock import MockBroker

        return BrokerGateway(MockBroker(), settings)

    from msa.broker.toss.adapter import TossBroker
    from msa.broker.toss.client import TossClient

    settings.require_credentials()
    client = TossClient(
        client_id=settings.toss_client_id,
        client_secret=settings.toss_client_secret.get_secret_value(),
        token_cache_path=settings.token_cache_path,
        base_url=settings.toss_base_url,
        account_seq=settings.toss_account_seq,
    )
    return BrokerGateway(TossBroker(client), settings)
