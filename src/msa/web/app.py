"""localhost 웹 UI 백엔드. 모든 조작(연동 설정, 연결 테스트, 시세 조회, 자산 입력)을 화면에서 합니다."""

from __future__ import annotations

import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from msa import __version__
from msa.assets.manual import ManualAsset, ManualAssetIn
from msa.assets.models import ASSET_CLASS_LABEL
from msa.config import Settings
from msa.market.signals import SignalRules, evaluate
from msa.portfolio.service import PortfolioView
from msa.settings_store import SettingsUpdate
from msa.web.chat_routes import register as register_chat
from msa.web.runtime import Runtime, test_toss, test_upbit
from msa.web.sim_routes import register as register_sim
from msa.web.wealth_routes import register as register_wealth

STATIC = Path(__file__).parent / "static"
# Windows 레지스트리가 .js 를 text/plain 으로 등록해 둔 PC 에서도 스크립트가 실행되도록 고정
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def require_write_header(x_msa: str | None = Header(default=None)) -> None:
    # 다른 사이트에서 보낸 위조 요청 차단: 이 UI 의 fetch 만 커스텀 헤더를 붙입니다.
    if x_msa != "1":
        raise HTTPException(status_code=403, detail="missing X-MSA header")


W = [Depends(require_write_header)]


def create_app(settings: Settings, sources=None, usd_krw=None, background: bool = True,
               claude_client_factory=None) -> FastAPI:
    rt = Runtime(settings, sources, usd_krw)
    wealth = None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await rt.start()
        if background:
            wealth.start()  # 매일 자산 스냅샷, 주 1회 부동산 실거래가 갱신
        try:
            yield
        finally:
            await wealth.stop()
            await rt.stop()

    app = FastAPI(title="MS 자산 비서", version=__version__, lifespan=lifespan)
    app.state.rt = rt

    if settings.web_host in ("127.0.0.1", "localhost"):
        # DNS 리바인딩 방지: localhost 로 들어온 요청만 허용
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    # ---- 상태 / 포트폴리오 ------------------------------------------------
    @app.get("/api/status")
    async def status():
        s = rt.settings
        return {
            "version": __version__,
            "mock": s.mock,
            "trading_enabled": s.trading_enabled,
            "configured": s.mock or s.toss_enabled or s.upbit_enabled,
            "sources": [{"name": x.name, "label": x.label} for x in rt.sources],
            "asset_classes": [{"key": k.value, "label": v} for k, v in ASSET_CLASS_LABEL.items()],
        }

    @app.get("/api/portfolio", response_model=PortfolioView)
    async def portfolio(refresh: bool = False):
        return await rt.cache.get(force=refresh)

    @app.get("/api/history")
    async def history(days: int = 365):
        return rt.snapshots.history(limit=max(1, min(days, 3650)))

    @app.get("/api/quotes")
    async def quotes(symbols: str = Query(..., max_length=500)):
        syms = [x.strip() for x in symbols.replace(" ", ",").split(",") if x.strip()][:20]
        if not syms:
            raise HTTPException(422, "종목을 입력하세요")
        return await rt.quotes(syms)

    # ---- 시장 브리핑 ------------------------------------------------------
    @app.get("/api/briefing")
    async def briefing(refresh: bool = False):
        return await rt.briefing.get(force=refresh)

    # ---- 매매 신호 (주문 없음) ------------------------------------------------
    @app.get("/api/signals")
    async def signals(refresh: bool = False):
        b = await rt.briefing.get(force=refresh)
        rules = rt.signal_rules.load()
        names = {e["symbol"]: e.get("name", e["symbol"]) for e in b["etfs"]}
        missing = [{"symbol": e["symbol"], "name": e.get("name"), "error": e["error"]} for e in b["etfs"] if e.get("error")]
        rows = evaluate(rt.briefing.bars, names, rules, [e["symbol"] for e in b["etfs"]])
        return {"as_of": b["as_of"], "mock": b["mock"], "rules": rules, "rows": rows + missing,
                "dual_momentum": b["dual_momentum"]}

    @app.get("/api/signals/rules", response_model=SignalRules)
    async def get_rules():
        return rt.signal_rules.load()

    @app.put("/api/signals/rules", response_model=SignalRules, dependencies=W)
    async def put_rules(r: SignalRules):
        return rt.signal_rules.save(r)

    # ---- 연동 설정 --------------------------------------------------------
    @app.get("/api/settings")
    async def get_settings():
        return rt.settings_store.public_view(rt.settings)

    @app.put("/api/settings", dependencies=W)
    async def put_settings(upd: SettingsUpdate):
        try:
            rt.settings_store.save(upd)
        except ValueError as e:
            raise HTTPException(422, str(e))
        await rt.rebuild()
        return rt.settings_store.public_view(rt.settings)

    @app.post("/api/connections/{name}/test", dependencies=W)
    async def test_connection(name: str):
        if name == "toss":
            return {"steps": await test_toss(rt.settings)}
        if name == "upbit":
            return {"steps": await test_upbit(rt.settings)}
        raise HTTPException(404, "unknown connection")

    @app.get("/api/public-ip")
    async def public_ip():
        # 허용 IP 등록을 돕기 위해 외부 서비스(api.ipify.org)에 이 PC 의 공인 IP 를 묻습니다.
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get("https://api.ipify.org", params={"format": "json"})
                return {"ip": r.json()["ip"]}
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"공인 IP 확인 실패: {e}")

    # ---- 직접 입력 자산 ---------------------------------------------------
    @app.get("/api/manual-assets", response_model=list[ManualAsset])
    async def list_manual():
        return rt.manual.list()

    @app.post("/api/manual-assets", response_model=ManualAsset, dependencies=W)
    async def create_manual(a: ManualAssetIn):
        r = rt.manual.create(a)
        rt.cache.invalidate()
        return r

    @app.put("/api/manual-assets/{id_}", response_model=ManualAsset, dependencies=W)
    async def update_manual(id_: int, a: ManualAssetIn):
        r = rt.manual.update(id_, a)
        if not r:
            raise HTTPException(404, "not found")
        rt.cache.invalidate()
        return r

    @app.delete("/api/manual-assets/{id_}", dependencies=W)
    async def delete_manual(id_: int):
        if not rt.manual.delete(id_):
            raise HTTPException(404, "not found")
        rt.cache.invalidate()
        return {"ok": True}

    wealth = register_wealth(app, rt, require_write_header)  # 순자산·추이·리밸런싱·현금흐름·세금·부동산
    register_chat(app, rt, wealth, require_write_header, claude_client_factory)  # Claude 채팅 (조회 전용)
    register_sim(app, rt, require_write_header)  # 투자 실험실 (가상 자금, 주문 없음)

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
