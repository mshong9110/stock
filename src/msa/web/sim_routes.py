"""투자 실험실 API (/api/sim/...). 가상 자금 계산만 하며 주문 경로와 연결되지 않습니다."""

from __future__ import annotations

import asyncio
from datetime import date

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

import anthropic

from msa.sim import ai as AI
from msa.sim import engine as E
from msa.sim.service import CAPITAL, MIN_START_YEAR, NotReady, SimService
from msa.sim.strategies import GROUPS, STRATEGIES
from msa.sim.universe import ASSETS, BENCH_KR, BENCH_US


class PaperIn(BaseModel):
    strategies: list[str] = Field(min_length=1, max_length=60)


def _ai_error(e: Exception) -> str:
    from msa.assistant.chat import _error_text

    return _error_text(e)


def register(app: FastAPI, rt, write_dep, client_factory=None) -> None:
    holder: dict = {"key": None, "svc": None}
    factory = client_factory or (lambda key: anthropic.AsyncAnthropic(api_key=key, max_retries=2))

    def svc() -> SimService:
        s = rt.settings
        key = (s.mock, str(s.data_dir))
        if holder["key"] != key:
            async def fx_now():
                b = rt.stock_broker
                if b is None:
                    raise RuntimeError("no broker")
                return await b.get_usd_krw()

            holder["svc"] = SimService(s.data_dir / ("sim-mock.sqlite3" if s.mock else "sim.sqlite3"),
                                       lambda: getattr(rt.stock_broker, "client", None), fx_now, mock=s.mock)
            holder["key"] = key
        return holder["svc"]

    app.state.sim = svc
    r = APIRouter(prefix="/api/sim")
    W = [Depends(write_dep)]

    @r.get("/meta")
    async def meta():
        return {
            "capital": CAPITAL,
            "benchmarks": {"spy": BENCH_US, "kospi": BENCH_KR},
            "min_start_year": MIN_START_YEAR, "max_start_year": date.today().year - 1,
            "costs": E.COSTS,
            "groups": GROUPS,
            "strategies": [{"key": s.key, "name": s.name, "desc": s.desc, "group": s.group, "schedule": s.schedule,
                            "source": s.source, "paper_only": False} for s in STRATEGIES]
            + [{"key": ai.key, "name": ai.name, "desc": ai.desc, "group": ai.group, "schedule": "monthly",
                "source": "Anthropic Claude", "paper_only": True} for ai in [AI.strategy([])]],
            "assets": [{"symbol": a.symbol, "name": a.name, "market": a.market, "kind": a.kind} for a in ASSETS],
        }

    @r.get("/data")
    async def data():
        return svc().data_status()

    @r.post("/data/update", dependencies=W)
    async def update():
        sv = svc()
        sv.updater.start()
        await asyncio.sleep(0)
        return sv.data_status()

    @r.get("/backtest")
    async def backtest(start_year: int = Query(2012, ge=MIN_START_YEAR, le=2100)):
        try:
            return await asyncio.to_thread(svc().backtest, start_year)
        except NotReady as e:
            raise HTTPException(409, str(e))

    @r.get("/paper")
    async def paper():
        return await asyncio.to_thread(svc().paper)

    @r.post("/paper", dependencies=W)
    async def paper_create(body: PaperIn):
        try:
            ids = svc().paper_create(body.strategies)
        except ValueError as e:
            raise HTTPException(422, str(e))
        return {"ids": ids}

    @r.delete("/paper/{id_}", dependencies=W)
    async def paper_delete(id_: int):
        if not svc().paper_delete(id_):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @r.get("/formula")
    async def formula():
        try:
            return await asyncio.to_thread(svc().formula)
        except NotReady as e:
            raise HTTPException(409, str(e))

    @r.post("/formula/fit", dependencies=W)
    async def formula_fit():
        sv = svc()
        if not sv.opt_status["running"]:
            sv.opt_status["running"] = True  # 두 번 눌러도 한 번만
            holder["fit"] = asyncio.create_task(asyncio.to_thread(sv.formula_fit))
        return {"status": sv.opt_status}

    def _key() -> str:
        return rt.settings.anthropic_api_key.get_secret_value()

    @r.get("/ai")
    async def ai_status():
        st = await asyncio.to_thread(svc().ai_status)
        return {**st, "has_key": bool(_key()), "model": rt.settings.anthropic_model or "claude-opus-5-5"}

    @r.post("/ai/decide", dependencies=W)
    async def ai_decide(force: bool = False):
        key = _key()
        if not key:
            raise HTTPException(409, "Claude API 키가 필요합니다. 연동 설정에서 Anthropic API 키를 넣어 주세요.")
        try:
            return await svc().ai_decide(factory(key), rt.settings.anthropic_model or "claude-opus-5-5", force)
        except NotReady as e:
            raise HTTPException(409, str(e))
        except anthropic.APIError as e:
            raise HTTPException(502, _ai_error(e))
        except (RuntimeError, ValueError) as e:
            raise HTTPException(502, str(e))

    app.include_router(r)
