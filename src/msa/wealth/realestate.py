"""국토교통부 아파트 매매 실거래가(공공데이터포털)로 직접 입력한 부동산 시세를 갱신합니다.

API: https://www.data.go.kr/data/15126468/openapi.do (국토교통부_아파트 매매 실거래가 상세 자료)
- 요청: LAWD_CD(시군구 5자리), DEAL_YMD(계약년월 6자리), 서비스키
- 응답: XML, 거래금액은 만원 단위 문자열("82,500"), 해제된 거래는 cdealType=O
"""

from __future__ import annotations

import json
import re
import statistics
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

import httpx

from msa.wealth.store import RealEstateLink

URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
ROWS = 1000


class MolitError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def regions() -> dict[str, str]:
    """시군구 코드(법정동 앞 5자리) → 이름. 출처: 행정표준코드 법정동코드."""
    return json.loads((Path(__file__).parent / "lawd_codes.json").read_text(encoding="utf-8"))


def _norm(s: str) -> str:
    return re.sub(r"[\s()\-·.,]", "", s or "").lower()


def _txt(el: ET.Element, *tags: str) -> str:
    for t in tags:
        v = el.findtext(t)
        if v is not None:
            return v.strip()
    return ""


def parse_deals(xml_text: str) -> tuple[list[dict], int]:
    """XML 응답 → (거래 목록, 전체 건수). 오류 응답이면 MolitError."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        snippet = xml_text.strip()[:200]
        raise MolitError(f"응답을 읽을 수 없습니다: {snippet}")
    # 인증 오류 등은 OpenAPI_ServiceResponse 형식으로 옵니다
    auth = root.findtext(".//returnAuthMsg") or root.findtext(".//errMsg")
    if root.tag == "OpenAPI_ServiceResponse" or (auth and not root.findtext(".//resultCode")):
        raise MolitError(_explain(auth or "알 수 없는 오류"))
    code = root.findtext(".//resultCode") or ""
    if code not in ("00", "000"):
        raise MolitError(_explain(f"{code} {root.findtext('.//resultMsg') or ''}".strip()))
    total = int(root.findtext(".//totalCount") or 0)
    deals = []
    for it in root.iter("item"):
        amt = _txt(it, "dealAmount", "거래금액").replace(",", "")
        if not amt.isdigit():
            continue
        try:
            d = date(int(_txt(it, "dealYear", "년")), int(_txt(it, "dealMonth", "월")), int(_txt(it, "dealDay", "일")))
        except ValueError:
            continue
        deals.append({
            "apt_name": _txt(it, "aptNm", "아파트"),
            "umd_nm": _txt(it, "umdNm", "법정동"),
            "area": float(_txt(it, "excluUseAr", "전용면적") or 0),
            "price": int(amt) * 10_000,
            "date": d.isoformat(),
            "floor": _txt(it, "floor", "층"),
            "build_year": _txt(it, "buildYear", "건축년도"),
            "cancelled": _txt(it, "cdealType", "해제여부").upper() in ("O", "Y"),
            "road": _road(_txt(it, "roadNm"), _txt(it, "roadNmBonbun"), _txt(it, "roadNmBubun")),
            "jibun": _txt(it, "jibun", "지번"),
            "apt_seq": _txt(it, "aptSeq"),
        })
    return deals, total


def _road(name: str, bon: str, bu: str) -> str:
    """도로명 주소: '테헤란로', '00152', '00000' → '테헤란로 152'."""
    if not name or not bon.strip("0"):
        return ""
    if not bon.isdigit():
        return f"{name} {bon}"
    b = str(int(bon)) + (f"-{int(bu)}" if bu.isdigit() and bu.strip("0") else "")
    return f"{name} {b}"


def _explain(msg: str) -> str:
    m = msg.upper()
    if "SERVICE_KEY_IS_NOT_REGISTERED" in m or "SERVICE KEY IS NOT REGISTERED" in m or m.startswith("30 "):
        return f"{msg} → 서비스키가 등록되지 않았습니다. 활용신청 승인 후 1~2시간 뒤에 다시 해 보세요. '일반 인증키(Decoding)' 를 붙여넣으세요."
    if "LIMITED_NUMBER_OF_SERVICE_REQUESTS" in m or m.startswith("22"):
        return f"{msg} → 오늘 호출 한도를 넘었습니다. 내일 다시 갱신됩니다."
    if "UNREGISTERED" in m or "NO_OPENAPI_SERVICE" in m or m.startswith("12"):
        return f"{msg} → 이 키로 '아파트 매매 실거래가 상세 자료' 활용신청이 되어 있는지 확인하세요."
    return msg


def month_list(months: int, today: date | None = None) -> list[str]:
    t = today or date.today()
    y, m = t.year, t.month
    out = []
    for _ in range(months):
        out.append(f"{y}{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


class MolitClient:
    def __init__(self, service_key: str, http: httpx.AsyncClient | None = None):
        if not service_key:
            raise MolitError("공공데이터포털 서비스키를 먼저 저장하세요.")
        # 포털의 '인코딩' 키를 붙여넣어도 이중 인코딩되지 않게 한 번 풀어 둡니다
        self.key = unquote(service_key.strip()) if "%" in service_key else service_key.strip()
        self.http = http or httpx.AsyncClient(timeout=20)
        self._own = http is None

    async def deals(self, lawd_cd: str, ymd: str) -> list[dict]:
        out, page = [], 1
        while True:
            r = await self.http.get(URL, params={"serviceKey": self.key, "LAWD_CD": lawd_cd, "DEAL_YMD": ymd,
                                                 "pageNo": page, "numOfRows": ROWS})
            if r.status_code >= 400 and "<" not in r.text[:5]:
                raise MolitError(f"HTTP {r.status_code}: {r.text[:200]}")
            items, total = parse_deals(r.text)
            out += items
            if page * ROWS >= total or not items:
                return out
            page += 1

    async def aclose(self) -> None:
        if self._own:
            await self.http.aclose()


class MockMolitClient:
    """모의 모드용: 키 없이 화면 흐름을 확인할 수 있는 예시 거래."""

    _APTS = [("예시래미안", "예시동", 84.97, 865_000_000), ("예시자이", "예시동", 59.99, 820_000_000),
             ("예시힐스테이트", "샘플동", 114.8, 1_480_000_000)]

    async def deals(self, lawd_cd: str, ymd: str) -> list[dict]:
        out = []
        seed = int(ymd) % 97
        today = date.today().isoformat()
        for i, (name, umd, area, base) in enumerate(self._APTS):
            for k in range(3):
                drift = 1 + ((seed + i * 7 + k * 3) % 11 - 5) / 200
                out.append({"apt_name": name, "umd_nm": umd, "area": area, "price": int(base * drift / 10_000) * 10_000,
                            "date": f"{ymd[:4]}-{ymd[4:]}-{(5 + k * 9):02d}", "floor": str(3 + k * 5),
                            "build_year": "2015", "cancelled": False})
        return [d for d in out if d["date"] <= today]

    async def aclose(self) -> None:
        return None


def match(deals: list[dict], apt_name: str, area: float, tol: float, umd_nm: str | None = None) -> list[dict]:
    key = _norm(apt_name)
    out = [d for d in deals
           if not d["cancelled"] and key in _norm(d["apt_name"]) and abs(d["area"] - area) <= tol
           and (not umd_nm or _norm(umd_nm) in _norm(d["umd_nm"]))]
    out.sort(key=lambda d: d["date"], reverse=True)
    return out


async def find_deals(client, link: RealEstateLink | dict) -> list[dict]:
    """연동 조건에 맞는 거래를 최근 달부터 찾습니다. 표본 수가 채워지면 더 과거로 가지 않습니다."""
    g = link if isinstance(link, dict) else link.model_dump()
    found: list[dict] = []
    for ymd in month_list(int(g.get("months") or 6)):
        found += match(await client.deals(g["lawd_cd"], ymd), g["apt_name"], float(g["area"]),
                       float(g.get("area_tol") or 3), g.get("umd_nm"))
        if len(found) >= int(g.get("sample") or 3):
            break
    found.sort(key=lambda d: d["date"], reverse=True)
    return found


def estimate(deals: list[dict], sample: int) -> Decimal | None:
    """최근 n건 거래가의 중앙값 (극단적인 층·급매 영향 완화)."""
    if not deals:
        return None
    return Decimal(int(statistics.median(d["price"] for d in deals[:sample])))


async def complexes(client, lawd_cd: str, months: int = 3) -> list[dict]:
    """한 시군구에서 최근 거래가 있는 단지·면적 목록 (연동 대상 고르기용)."""
    agg: dict[tuple, dict] = {}
    for ymd in month_list(months):
        for d in await client.deals(lawd_cd, ymd):
            if d["cancelled"]:
                continue
            k = (d["apt_name"], d["umd_nm"], round(d["area"], 2))
            a = agg.setdefault(k, {"apt_name": k[0], "umd_nm": k[1], "area": k[2], "count": 0, "last_price": 0,
                                   "last_date": ""})
            a["count"] += 1
            if d["date"] > a["last_date"]:
                a["last_date"], a["last_price"] = d["date"], d["price"]
    return sorted(agg.values(), key=lambda a: (a["umd_nm"], a["apt_name"], a["area"]))
