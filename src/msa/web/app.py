"""localhost 웹 UI 백엔드. 이후 자동매매 엔진과 MCP 서버도 이 프로세스에 붙습니다."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from msa import __version__
from msa.assets.manual import ManualAsset, ManualAssetIn, ManualAssetStore, ManualSource
from msa.assets.models import ASSET_CLASS_LABEL
from msa.assets.sources import StockBrokerSource
from msa.config import Settings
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

    def invalidate(self) -> None:
        self._view = None

    async def get(self, force: bool = False) -> PortfolioView:
        async with self._lock:
            if force or self._view is None or time.monotonic() - self._at > CACHE_SEC:
                self._view = await self.service.build()
                self._at = time.monotonic()
                self.store.save(self._view)
            return self._view


def build_sources(settings: Settings, manual_store: ManualAssetStore):
    """설정에 따라 자산 출처와 환율 함수를 만듭니다. 반환: (sources, usd_krw, closers)"""
    sources, closers = [], []
    fx_broker = None

    if settings.mock:
        from msa.broker.mock import MockBroker
        from msa.broker.upbit.source import MockUpbitSource

        fx_broker = MockBroker()
        toss = StockBrokerSource(fx_broker, name="toss")
        toss.label = "토스증권 (모의)"
        sources += [toss, MockUpbitSource()]
        _seed_demo_manual(manual_store)
    else:
        if settings.toss_enabled:
            from msa.gateway import build_gateway

            gw = build_gateway(settings)
            fx_broker = gw.broker
            sources.append(StockBrokerSource(gw.broker, name="toss"))
            closers.append(gw.aclose)
        if settings.upbit_enabled:
            from msa.broker.upbit.client import UpbitClient
            from msa.broker.upbit.source import UpbitSource

            up = UpbitSource(UpbitClient(settings.upbit_access_key, settings.upbit_secret_key.get_secret_value()))
            sources.append(up)
            closers.append(up.aclose)

    sources.append(ManualSource(manual_store))

    async def usd_krw() -> Decimal | None:
        if fx_broker is not None:
            return await fx_broker.get_usd_krw()
        return Decimal(str(settings.usd_krw_fallback)) if settings.usd_krw_fallback else None

    return sources, usd_krw, closers


def _seed_demo_manual(store: ManualAssetStore) -> None:
    if store.list():
        return
    from msa.assets.models import AssetClass

    store.create(ManualAssetIn(asset_class=AssetClass.REAL_ESTATE, name="예시) 아파트 (시세 직접 입력)",
                               value=Decimal("850000000"), cost=Decimal("720000000"), note="모의 데이터"))
    store.create(ManualAssetIn(asset_class=AssetClass.CASH, name="예시) 정기예금", value=Decimal("30000000"),
                               cost=Decimal("30000000")))
    store.create(ManualAssetIn(asset_class=AssetClass.OTHER, name="예시) 금 현물", value=Decimal("4200000"),
                               cost=Decimal("3600000")))


def require_write_header(x_msa: str | None = Header(default=None)) -> None:
    # 다른 사이트에서 보낸 위조 요청 차단: 이 UI 의 fetch 만 커스텀 헤더를 붙입니다.
    if x_msa != "1":
        raise HTTPException(status_code=403, detail="missing X-MSA header")


def create_app(settings: Settings, sources=None, usd_krw=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        manual = ManualAssetStore(settings.db_path)
        closers = []
        srcs, fx = sources, usd_krw
        if srcs is None:
            srcs, fx, closers = build_sources(settings, manual)
        app.state.manual = manual
        app.state.sources = srcs
        app.state.store = SnapshotStore(settings.db_path)
        app.state.cache = PortfolioCache(PortfolioService(srcs, fx), app.state.store)
        try:
            yield
        finally:
            for c in closers:
                await c()

    app = FastAPI(title="MS 자산 비서", version=__version__, lifespan=lifespan)

    if settings.web_host in ("127.0.0.1", "localhost"):
        # DNS 리바인딩 방지: localhost 로 들어온 요청만 허용
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.get("/api/status")
    async def status():
        return {
            "version": __version__,
            "mock": settings.mock,
            "trading_enabled": settings.trading_enabled,
            "sources": [{"name": s.name, "label": s.label} for s in app.state.sources],
            "asset_classes": [{"key": k.value, "label": v} for k, v in ASSET_CLASS_LABEL.items()],
        }

    @app.get("/api/portfolio", response_model=PortfolioView)
    async def portfolio(refresh: bool = False):
        return await app.state.cache.get(force=refresh)

    @app.get("/api/history")
    async def history(days: int = 365):
        return app.state.store.history(limit=max(1, min(days, 3650)))

    @app.get("/api/manual-assets", response_model=list[ManualAsset])
    async def list_manual():
        return app.state.manual.list()

    @app.post("/api/manual-assets", response_model=ManualAsset, dependencies=[Depends(require_write_header)])
    async def create_manual(a: ManualAssetIn):
        r = app.state.manual.create(a)
        app.state.cache.invalidate()
        return r

    @app.put("/api/manual-assets/{id_}", response_model=ManualAsset, dependencies=[Depends(require_write_header)])
    async def update_manual(id_: int, a: ManualAssetIn):
        r = app.state.manual.update(id_, a)
        if not r:
            raise HTTPException(404, "not found")
        app.state.cache.invalidate()
        return r

    @app.delete("/api/manual-assets/{id_}", dependencies=[Depends(require_write_header)])
    async def delete_manual(id_: int):
        if not app.state.manual.delete(id_):
            raise HTTPException(404, "not found")
        app.state.cache.invalidate()
        return {"ok": True}

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
