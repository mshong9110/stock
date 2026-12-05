"""브로커 어댑터 인터페이스. 토스증권 외 증권사(KIS 등)를 붙일 때 이 인터페이스를 구현합니다."""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol

from msa.broker.models import Account, OrderRequest, PortfolioSnapshot, Quote


class BrokerAdapter(Protocol):
    name: str

    async def list_accounts(self) -> list[Account]: ...

    async def get_quotes(self, symbols: list[str]) -> list[Quote]: ...

    async def get_portfolio(self) -> PortfolioSnapshot: ...

    async def get_usd_krw(self) -> Decimal:
        """원화 환산용 USD/KRW 매매기준율."""
        ...

    async def place_order(self, order: OrderRequest) -> dict: ...

    async def aclose(self) -> None: ...
