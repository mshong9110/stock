"""자산 관리 확장 API (/api/wealth/...). 화면의 버튼이 모두 이 경로를 씁니다."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from msa.wealth import realestate as R
from msa.wealth.analytics import ALLOC_GROUPS
from msa.wealth.service import WealthService
from msa.wealth.store import (
    CASHFLOW_LABEL,
    LIABILITY_LABEL,
    TAX_LABEL,
    Cashflow,
    CashflowIn,
    Liability,
    LiabilityIn,
    RealEstateLink,
    RealEstateLinkIn,
)


class TargetsIn(BaseModel):
    targets: dict[str, float]
    band: float = Field(default=5.0, ge=0.5, le=50)
    exclude_real_estate: bool = False


class TaxInputsIn(BaseModel):
    realized_ytd: Decimal = Decimal(0)
    other_fin_income: Decimal = Field(default=Decimal(0), ge=0)


class PreviewIn(BaseModel):
    lawd_cd: str = Field(pattern=r"^\d{5}$")
    apt_name: str = Field(min_length=1, max_length=100)
    umd_nm: str | None = None
    area: Decimal = Field(gt=0)
    area_tol: Decimal = Decimal(3)
    share: Decimal = Field(default=Decimal(1), gt=0, le=1)
    months: int = Field(default=6, ge=1, le=24)
    sample: int = Field(default=3, ge=1, le=20)


class UpdateIn(BaseModel):
    ids: list[int] | None = None


def register(app: FastAPI, rt, write_dep) -> WealthService:
    w = WealthService(rt)
    rt.view_listeners.append(w.on_view)
    r = APIRouter(prefix="/api/wealth")
    W = [Depends(write_dep)]

    def nf(x):
        if not x:
            raise HTTPException(404, "not found")
        return x

    @r.get("/meta")
    async def meta():
        return {
            "liability_kinds": [{"key": k.value, "label": v} for k, v in LIABILITY_LABEL.items()],
            "cashflow_kinds": [{"key": k.value, "label": v} for k, v in CASHFLOW_LABEL.items()],
            "tax_kinds": [{"key": k.value, "label": v} for k, v in TAX_LABEL.items()],
            "alloc_groups": [{"key": k, "label": v[0], "classes": list(v[1])} for k, v in ALLOC_GROUPS.items()],
        }

    # ---- 순자산 · 부채 --------------------------------------------------------
    @r.get("/summary")
    async def summary():
        return await w.summary()

    @r.get("/liabilities", response_model=list[Liability])
    async def list_liab():
        return w.store.liabilities()

    @r.post("/liabilities", response_model=Liability, dependencies=W)
    async def add_liab(a: LiabilityIn):
        x = w.store.add_liability(a)
        w.on_view(await w.view())
        return x

    @r.put("/liabilities/{id_}", response_model=Liability, dependencies=W)
    async def put_liab(id_: int, a: LiabilityIn):
        x = nf(w.store.update_liability(id_, a))
        w.on_view(await w.view())
        return x

    @r.delete("/liabilities/{id_}", dependencies=W)
    async def del_liab(id_: int):
        nf(w.store.delete_liability(id_))
        w.on_view(await w.view())
        return {"ok": True}

    # ---- 자산 추이 ----------------------------------------------------------
    @r.get("/history")
    async def history(days: int = 3650):
        from msa.wealth.analytics import monthly_summary

        daily = w.daily(max(1, min(days, 3650)))
        return {"daily": daily, "monthly": monthly_summary(daily)}

    @r.post("/snapshot", dependencies=W)
    async def snapshot():
        v = await w.view(force=True)  # 캐시 갱신 시 스냅샷과 부채가 함께 저장됩니다
        return {"ok": any(s.ok for s in v.sources), "day": v.as_of.date().isoformat(), "total_value_krw": v.total_value_krw}

    # ---- 배분 · 리밸런싱 --------------------------------------------------------
    @r.get("/allocation")
    async def allocation(extra: str = Query("0", max_length=30)):
        try:
            x = Decimal(extra.replace(",", "") or "0")
        except InvalidOperation:
            raise HTTPException(422, "추가 투자금은 숫자로 입력하세요")
        if x < 0:
            raise HTTPException(422, "추가 투자금은 0 이상")
        return await w.allocation(x)

    @r.put("/allocation/targets", dependencies=W)
    async def put_targets(t: TargetsIn):
        bad = [k for k in t.targets if k not in ALLOC_GROUPS]
        if bad or any(v < 0 or v > 100 for v in t.targets.values()):
            raise HTTPException(422, "목표 비중은 0~100% 이고, 자산군은 주식·코인·부동산·현금·기타입니다")
        groups = [g for g in ALLOC_GROUPS if not (t.exclude_real_estate and g == "REAL_ESTATE")]
        s = round(sum(t.targets.get(g, 0) for g in groups), 6)
        if s != 100:
            raise HTTPException(422, f"목표 비중의 합이 100% 가 되어야 합니다 (지금 {s:g}%)")
        w.store.set_kv("alloc", t.model_dump())
        return await w.allocation()

    # ---- 현금흐름 -----------------------------------------------------------
    @r.get("/cashflows", response_model=list[Cashflow])
    async def list_cf():
        return w.store.cashflows()

    @r.post("/cashflows", response_model=Cashflow, dependencies=W)
    async def add_cf(a: CashflowIn):
        return w.store.add_cashflow(a)

    @r.put("/cashflows/{id_}", response_model=Cashflow, dependencies=W)
    async def put_cf(id_: int, a: CashflowIn):
        return nf(w.store.update_cashflow(id_, a))

    @r.delete("/cashflows/{id_}", dependencies=W)
    async def del_cf(id_: int):
        nf(w.store.delete_cashflow(id_))
        return {"ok": True}

    @r.get("/calendar")
    async def calendar(year: int | None = None):
        y = year or date.today().year
        if y < 2000 or y > 2100:
            raise HTTPException(422, "year")
        return await w.calendar(y)

    # ---- 세금 --------------------------------------------------------------
    @r.get("/tax")
    async def tax():
        return await w.tax()

    @r.put("/tax/inputs", dependencies=W)
    async def put_tax(t: TaxInputsIn):
        w.store.set_kv("tax_inputs", {"year": date.today().year, "realized_ytd": str(t.realized_ytd),
                                      "other_fin_income": str(t.other_fin_income)})
        return await w.tax()

    # ---- 부동산 실거래가 -------------------------------------------------------
    def re_err(e: Exception):
        raise HTTPException(502, str(e)[:400])

    @r.get("/realestate/regions")
    async def regions():
        return [{"code": k, "name": v} for k, v in R.regions().items()]

    @r.get("/realestate/complexes")
    async def complexes(lawd_cd: str = Query(pattern=r"^\d{5}$")):
        try:
            return await w.re_complexes(lawd_cd)
        except Exception as e:  # noqa: BLE001
            re_err(e)

    @r.post("/realestate/preview", dependencies=W)
    async def preview(p: PreviewIn):
        try:
            return await w.re_preview(p.model_dump())
        except Exception as e:  # noqa: BLE001
            re_err(e)

    @r.post("/realestate/test", dependencies=W)
    async def re_test():
        return {"steps": await w.re_test()}

    @r.get("/realestate/links")
    async def links():
        man = {a.id: a for a in w.manual().list()}
        out = []
        for x in w.store.links():
            a = man.get(x.manual_id)
            out.append({**x.model_dump(), "asset_name": a.name if a else None, "asset_value": a.value if a else None,
                        "region": R.regions().get(x.lawd_cd, x.lawd_cd)})
        return {"links": out, "last_run": w.store.get_kv("realestate_last_run"),
                "every_days": 7, "key_set": bool(rt.settings.molit_service_key.get_secret_value()),
                "mock": rt.settings.mock}

    @r.post("/realestate/links", response_model=RealEstateLink, dependencies=W)
    async def add_link(a: RealEstateLinkIn):
        m = w.manual().get(a.manual_id)
        if not m or m.asset_class != "REAL_ESTATE":
            raise HTTPException(422, "직접 입력 자산 중 부동산을 골라 주세요")
        return w.store.upsert_link(a)

    @r.delete("/realestate/links/{id_}", dependencies=W)
    async def del_link(id_: int):
        nf(w.store.delete_link(id_))
        return {"ok": True}

    @r.post("/realestate/update", dependencies=W)
    async def re_update(u: UpdateIn):
        return {"results": await w.re_update(u.ids)}

    app.include_router(r)
    return w
