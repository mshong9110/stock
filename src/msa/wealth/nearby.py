"""근처 아파트 추천: 기준 위치에서 반경 안의 단지를 실거래가로 묶고, 내 자금·대출로 살 수 있는 곳을 점수로 정렬합니다.

- 위치: OpenStreetMap Nominatim (키 없음, 1초에 1건). 찾은 좌표는 wealth_kv 에 영구 저장해 다음부터는 바로 씁니다.
- 거리: 직선거리. 먼저 법정동 중심으로 거르고, 상위 후보만 도로명 주소로 다시 찾아 정확히 잽니다.
- 점수는 거리·주변 대비 ㎡당 가격·연식·거래량·최근 흐름을 섞은 참고 지표이며 투자 권유가 아닙니다.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import statistics
import time
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Awaitable, Callable

import httpx

from msa.wealth import home as H
from msa.wealth import realestate as R

NOMINATIM = "https://nominatim.openstreetmap.org/search"
UA = "MSA-personal-asset-tool/0.1 (local, low volume)"
MAX_REGIONS = 6  # 한 번에 볼 시군구 수 (실거래가 호출 = 시군구 × 개월)
PRECISE_TOP = 30  # 도로명 주소로 다시 찾을 상위 후보 수
WEIGHTS = {"near": 0.30, "value": 0.25, "age": 0.20, "liquid": 0.15, "trend": 0.10}
WEIGHT_NAMES = {"near": "거리", "value": "주변 대비 가격", "age": "연식", "liquid": "거래량", "trend": "최근 흐름"}

Progress = Callable[[str], None]


@lru_cache(maxsize=1)
def centroids() -> dict[str, tuple[float, float]]:
    """시군구 중심 좌표 (OSM Nominatim 으로 한 번 만들어 둔 파일). 없는 코드는 같은 시의 다른 구 좌표로 채움."""
    raw = json.loads((Path(__file__).parent / "sgg_centroids.json").read_text(encoding="utf-8"))
    out = {k: (v[0], v[1]) for k, v in raw.items()}
    for code in R.regions():
        if code not in out:
            sib = next((v for k, v in raw.items() if k[:4] == code[:4]), None) or \
                next((v for k, v in raw.items() if k[:2] == code[:2]), None)
            if sib:
                out[code] = (sib[0], sib[1])
    return out


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(min(1.0, math.sqrt(h)))


def leaf_regions() -> list[str]:
    """실거래가 조회 단위: 구가 있는 시(수원시 41110 등)는 빼고 구만."""
    codes = list(R.regions())
    return [c for c in codes if not (c[4] == "0" and any(o != c and o[:4] == c[:4] for o in codes))]


def regions_near(pt: tuple[float, float], radius: float) -> list[str]:
    cs = centroids()
    d = sorted((km(pt, cs[c]), c) for c in leaf_regions() if c in cs)
    # 시군구 중심은 경계에서 수 km 떨어져 있으니 반경 + 여유 안의 시군구를 봅니다
    near = [c for dist, c in d if dist <= radius + 6][:MAX_REGIONS]
    return near or [d[0][1]]


# ---- 위치 찾기 -------------------------------------------------------------------
class Geocoder:
    _locks: dict[int, asyncio.Lock] = {}  # 이벤트 루프마다 하나 (테스트가 루프를 여러 번 만듦)
    _last = 0.0

    def __init__(self, store, http: httpx.AsyncClient | None = None, mock: bool = False):
        self.store, self.mock = store, mock
        self.http = http
        self._own = http is None and not mock
        if self._own:
            self.http = httpx.AsyncClient(timeout=20, headers={"User-Agent": UA, "Accept-Language": "ko"})
        self.calls = 0  # 이번 검색에서 새로 물어본 횟수

    async def aclose(self) -> None:
        if self._own and self.http:
            await self.http.aclose()

    async def find(self, q: str) -> tuple[float, float] | None:
        q = re.sub(r"\s+", " ", q).strip()
        m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)", q)
        if m:
            return float(m[1]), float(m[2])
        if self.mock:
            return self._fake(q)
        key = "geo:" + q
        hit = self.store.get_kv(key, "miss")
        if hit != "miss":
            return tuple(hit) if hit else None
        lock = Geocoder._locks.setdefault(id(asyncio.get_running_loop()), asyncio.Lock())
        async with lock:  # 사용 정책: 1초에 1건
            wait = Geocoder._last + 1.1 - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                r = await self.http.get(NOMINATIM, params={"q": q, "format": "jsonv2", "countrycodes": "kr", "limit": 1})
            finally:
                Geocoder._last = time.monotonic()
                self.calls += 1
        if r.status_code != 200:
            raise RuntimeError(f"위치 검색 실패 (HTTP {r.status_code}). 잠시 뒤 다시 해 보세요.")
        js = r.json()
        val = [round(float(js[0]["lat"]), 6), round(float(js[0]["lon"]), 6)] if js else None
        self.store.set_kv(key, val)  # 못 찾은 것도 저장해 같은 주소를 다시 묻지 않음
        return tuple(val) if val else None

    @staticmethod
    def _fake(q: str) -> tuple[float, float]:
        """모의 모드: 강남역 근처에 주소마다 고정된 가짜 좌표."""
        h = hashlib.sha1(q.encode()).digest()
        return 37.4979 + (h[0] - 128) / 128 * 0.03, 127.0276 + (h[1] - 128) / 128 * 0.035


# ---- 단지 묶기 -------------------------------------------------------------------
def _ymd(d: str) -> str:
    return d[:7]


def complexes(deals: list[dict], lawd_cd: str) -> list[dict]:
    """단지별: 면적대별 최근가, ㎡당 가격, 최근 3개월 흐름."""
    g: dict[str, list[dict]] = {}
    for d in deals:
        k = d.get("apt_seq") or f"{d['apt_name']}|{d['umd_nm']}"
        g.setdefault(k, []).append(d)
    recent_cut = _month_back(3)
    out = []
    for k, xs in g.items():
        xs.sort(key=lambda d: d["date"], reverse=True)
        first = xs[0]
        ppm = [d["price"] / d["area"] for d in xs if d["area"] > 0]
        rec = [d["price"] / d["area"] for d in xs if d["area"] > 0 and d["date"] >= recent_cut]
        old = [d["price"] / d["area"] for d in xs if d["area"] > 0 and d["date"] < recent_cut]
        sizes: dict[int, list[dict]] = {}
        for d in xs:
            sizes.setdefault(round(d["area"]), []).append(d)
        out.append({
            "key": k, "lawd_cd": lawd_cd, "apt_name": first["apt_name"], "umd_nm": first["umd_nm"],
            "road": next((d.get("road") for d in xs if d.get("road")), ""),
            "jibun": next((d.get("jibun") for d in xs if d.get("jibun")), ""),
            "build_year": int(first["build_year"]) if str(first.get("build_year") or "").isdigit() else None,
            "count": len(xs), "last_date": first["date"],
            "ppm2": statistics.median(ppm) if ppm else None,
            "trend": (statistics.median(rec) / statistics.median(old) - 1) if len(rec) >= 2 and len(old) >= 2 else None,
            "sizes": [{"area": round(statistics.median(d["area"] for d in v), 2), "count": len(v),
                       "price": int(statistics.median(d["price"] for d in v[:5])), "last_date": v[0]["date"],
                       "last_price": v[0]["price"]} for _, v in sorted(sizes.items())],
        })
    return out


def _month_back(n: int, today: date | None = None) -> str:
    t = today or date.today()
    y, m = t.year, t.month - n
    while m <= 0:
        y, m = y - 1, m + 12
    return f"{y}-{m:02d}-{t.day if t.day <= 28 else 28:02d}"


def market(deals: list[dict]) -> dict:
    """반경 안 거래의 월별 ㎡당 중앙값과 84㎡ 환산가."""
    by: dict[str, list[float]] = {}
    for d in deals:
        if d["area"] > 0:
            by.setdefault(_ymd(d["date"]), []).append(d["price"] / d["area"])
    months = sorted(by)
    rows = [{"month": m, "count": len(by[m]), "ppm2": round(statistics.median(by[m])),
             "p84": round(statistics.median(by[m]) * 84 / 1e6) * 1e6} for m in months]
    out = {"months": rows, "deals": sum(r["count"] for r in rows)}
    if len(rows) >= 6:
        head = [v for m in months[:3] for v in by[m]]
        tail = [v for m in months[-3:] for v in by[m]]
        out["change"] = statistics.median(tail) / statistics.median(head) - 1
        out["ppm2_now"] = round(statistics.median(tail))
    elif rows:
        out["ppm2_now"] = rows[-1]["ppm2"]
    return out


def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def score(c: dict, peers: list[dict], radius: float, area_trend: float | None, year: int) -> dict:
    """0~100 점과 항목별 점수. peers = 반경 안 다른 단지들 (주변 시세 비교용)."""
    near = _clip(1 - c["dist"] / radius)
    by = c["build_year"]
    same = [p["ppm2"] for p in peers if p["ppm2"] and p["build_year"] and by and abs(p["build_year"] - by) <= 7]
    pool = same if len(same) >= 5 else [p["ppm2"] for p in peers if p["ppm2"]]
    peer = statistics.median(pool) if pool else None
    rel = (peer / c["ppm2"] - 1) if peer and c["ppm2"] else 0.0  # +면 주변보다 쌈
    value = _clip(0.5 + rel * 3)
    age = _clip(1 - (year - by) / 35) if by else 0.4
    liquid = _clip(math.log1p(c["count"]) / math.log1p(30))
    tr = (c["trend"] - (area_trend or 0)) if c["trend"] is not None else None
    trend = _clip(0.5 + tr * 5) if tr is not None else 0.5
    parts = {"near": near, "value": value, "age": age, "liquid": liquid, "trend": trend}
    total = round(100 * sum(WEIGHTS[k] * v for k, v in parts.items()), 1)
    why = [f"기준 위치에서 {c['dist']:.1f}km"]
    if peer and abs(rel) >= 0.03:
        why.append(f"비슷한 연식 주변 단지보다 ㎡당 {abs(rel) * 100:.0f}% {'쌈' if rel > 0 else '비쌈'}")
    if by:
        why.append(f"{by}년 준공 ({year - by}년차)")
    why.append(f"최근 거래 {c['count']}건")
    if tr is not None and abs(tr) >= 0.02:
        why.append(f"최근 3개월 ㎡당 가격이 주변보다 {abs(tr) * 100:.0f}%p {'더 오름' if tr > 0 else '덜 오름'}")
    return {"score": total, "parts": {k: round(v * 100) for k, v in parts.items()}, "why": why,
            "peer_ppm2": round(peer) if peer else None, "rel": rel}


# ---- 검색 ------------------------------------------------------------------------
async def search(molit, geo: Geocoder, query: str, radius: float, months: int, prof: dict, cash: float,
                 existing_annual: float, progress: Progress = lambda s: None,
                 regulated_override: dict[str, bool] | None = None) -> dict:
    t0 = time.monotonic()
    progress("기준 위치를 찾는 중")
    pt = await geo.find(query)
    if not pt:
        raise ValueError("기준 위치를 찾지 못했습니다. 역 이름, 도로명 주소, '동 이름 + 구' 처럼 입력해 보세요.")
    codes = regions_near(pt, radius)
    names = R.regions()
    deals_by: dict[str, list[dict]] = {}
    for i, cd in enumerate(codes, 1):
        progress(f"실거래가 불러오는 중 ({i}/{len(codes)}) {names.get(cd, cd)}")
        deals_by[cd] = await H.region_deals(molit, cd, months)

    # 1) 법정동 중심으로 대략 거리
    umds = sorted({(cd, d["umd_nm"]) for cd, ds in deals_by.items() for d in ds if d["umd_nm"]})
    dong: dict[tuple[str, str], tuple[float, float] | None] = {}
    for i, (cd, u) in enumerate(umds, 1):
        if i % 5 == 1:
            progress(f"동네 위치 확인 중 ({i}/{len(umds)}) · 처음 한 번만 오래 걸립니다")
        dong[(cd, u)] = await geo.find(f"{u}, {names.get(cd, cd)}")

    near_deals, cxs = [], []
    for cd, ds in deals_by.items():
        for d in ds:
            p = dong.get((cd, d["umd_nm"]))
            if p and km(pt, p) <= radius + 0.7:
                near_deals.append(d)
        for c in complexes(ds, cd):
            p = dong.get((cd, c["umd_nm"]))
            if not p:
                continue
            c["dist"], c["loc"], c["precise"] = km(pt, p), p, False
            if c["dist"] <= radius + 1.0:
                cxs.append(c)

    # 2) 살 수 있는 가장 넓은 면적 고르기 (내 집 찾기 조건과 같은 계산)
    lo, hi = float(prof.get("min_area") or 0), float(prof.get("max_area") or 0)
    ro = regulated_override or {}
    cands = []
    for c in cxs:
        reg = ro.get(c["lawd_cd"], H.is_regulated(c["lawd_cd"]))
        cap = H.is_capital_area(c["lawd_cd"])
        fit, close = None, None
        for s in c["sizes"]:
            if (lo and s["area"] < lo) or (hi and s["area"] > hi):
                continue
            pl = H.plan(s["price"], s["area"], prof, cash, reg, cap, existing_annual)
            b = pl["best"]
            row = {**s, "ok": pl["ok"], "short": b["short"] if b else None, "loan": b["amount"] if b else 0,
                   "monthly": b["monthly"] if b else 0, "product": b["name"] if b else None,
                   "need_cash": b["need_cash"] if b else None, "costs": pl["costs"]["total"]}
            if pl["ok"]:
                fit = row  # sizes 는 면적 오름차순 → 마지막 ok 가 가장 넓음
            elif b and (close is None or b["short"] < close["short"]):
                close = row
        if fit or close:
            cands.append({**c, "pick": fit or close, "ok": bool(fit), "regulated": reg})

    year = date.today().year
    peers = cxs
    area_trend = None
    tr = [c["trend"] for c in cxs if c["trend"] is not None]
    if tr:
        area_trend = statistics.median(tr)

    def rank(xs):
        for c in xs:
            c.update(score(c, peers, radius, area_trend, year))
        xs.sort(key=lambda c: (not c["ok"], -c["score"]))

    rank(cands)
    # 3) 상위 후보는 도로명 주소로 다시 찾아 정확한 거리
    top = [c for c in cands if c["ok"]][:PRECISE_TOP] + [c for c in cands if not c["ok"]][:10]
    for i, c in enumerate(top, 1):
        if i % 5 == 1:
            progress(f"후보 단지 위치 확인 중 ({i}/{len(top)})")
        base = names.get(c["lawd_cd"], "")
        p = None
        if c["road"]:
            p = await geo.find(f"{base} {c['road']}")
        if not p and c["jibun"]:
            p = await geo.find(f"{base} {c['umd_nm']} {c['jibun']}")
        if p and km(p, c["loc"]) < 5:  # 엉뚱한 곳으로 찾힌 결과는 버림
            c["dist"], c["loc"], c["precise"] = km(pt, p), p, True
    cands = [c for c in cands if c["dist"] <= radius]
    rank(cands)

    ok = [c for c in cands if c["ok"]]
    stretch = sorted((c for c in cands if not c["ok"]), key=lambda c: c["pick"]["short"] or 0)[:15]
    return {
        "query": query, "point": pt, "radius": radius, "months": months, "cash": round(cash),
        "regions": [{"lawd_cd": cd, "name": names.get(cd, cd), "deals": len(deals_by[cd])} for cd in codes],
        "market": market(near_deals), "complexes": len(cxs),
        "ok": [_out(c) for c in ok[:60]], "ok_count": len(ok), "stretch": [_out(c) for c in stretch],
        "weights": {WEIGHT_NAMES[k]: v for k, v in WEIGHTS.items()},
        "geocode_calls": geo.calls, "took_sec": round(time.monotonic() - t0, 1),
        "searched_at": date.today().isoformat(),
    }


def _out(c: dict) -> dict:
    keep = ("apt_name", "umd_nm", "road", "lawd_cd", "build_year", "count", "last_date", "ppm2", "trend", "dist",
            "precise", "loc", "pick", "ok", "score", "parts", "why", "peer_ppm2", "regulated")
    o = {k: c.get(k) for k in keep}
    o["dist"] = round(c["dist"], 2)
    o["ppm2"] = round(c["ppm2"]) if c["ppm2"] else None
    o["region"] = R.regions().get(c["lawd_cd"], c["lawd_cd"])
    return o
