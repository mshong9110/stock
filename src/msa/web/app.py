"""localhost 웹 UI 백엔드. 이후 자동매매 엔진과 MCP 서버도 이 프로세스에 붙습니다."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from msa import __version__
from msa.broker.toss.errors import TossApiError
from msa.config import Settings
from msa.gateway import BrokerGateway, build_gateway
from msa.portfolio.service import PortfolioService, PortfolioView
from msa.portfolio.store import SnapshotStore

STATIC = Path(__file__).parent / "static"
CACHE_SEC = 15  # 레이트리밋 보호: 이 시간 안의 재요청은 캐시로 응답


class PortfolioCache:
    def __init__(self, service: PortfolioService, store: SnapshotStore):
        self.service = service
        self.store = store
        self._view: PortfolioView | None = None
        self._at = 0.0
        self._lock = asyncio.Lock()

    async def get(self, force: bool = False) -> PortfolioView:
        async with self._lock:
            if force or self._view is None or time.monotonic() - self._at > CACHE_SEC:
                self._view = await self.service.build()
                self._at = time.monotonic()
                self.store.save(self._view)
            return self._view


def create_app(settings: Settings, gateway: BrokerGateway | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        gw = gateway or build_gateway(settings)
        app.state.gw = gw
        app.state.store = SnapshotStore(settings.db_path)
        app.state.cache = PortfolioCache(PortfolioService(gw), app.state.store)
        try:
            yield
        finally:
            await gw.aclose()

    app = FastAPI(title="MS 주식 비서", version=__version__, lifespan=lifespan)

    if settings.web_host in ("127.0.0.1", "localhost"):
        # DNS 리바인딩 방지: localhost 로 들어온 요청만 허용
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.get("/api/status")
    async def status():
        return {
            "version": __version__,
            "source": app.state.gw.broker.name,
            "mock": app.state.gw.broker.name == "mock",
            "trading_enabled": settings.trading_enabled,
        }

    @app.get("/api/portfolio", response_model=PortfolioView)
    async def portfolio(refresh: bool = False):
        try:
            return await app.state.cache.get(force=refresh)
        except TossApiError as e:
            raise HTTPException(status_code=502, detail={"code": e.code, "message": e.message, "requestId": e.request_id})

    @app.get("/api/history")
    async def history(days: int = 365):
        return app.state.store.history(app.state.gw.broker.name, limit=max(1, min(days, 3650)))

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
