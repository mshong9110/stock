"""시장 데이터 수집기. 모두 조회 전용이며, 무료로 공개된 공식 출처만 씁니다.

- FRED (미국 세인트루이스 연준): 키 없이 받는 CSV 다운로드
- 한국은행 ECOS: 무료 인증키가 있을 때만 (기준금리)
- 토스증권: 연동돼 있을 때 국내 지수·국채 금리, ETF 일봉
- 업비트: 공개 시세 API (코인 일봉, 키 불필요)
- RSS: 한국은행·미 연준·유럽중앙은행 공식 피드. 제목·날짜·짧은 요약·링크만 보여주고 본문은 원문 사이트에서 봅니다.
"""

from __future__ import annotations

import csv
import html
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

UA = "MS-Asset-Assistant/0.1 (personal, read-only)"
MAX_FEED_BYTES = 2_000_000


@dataclass
class Series:
    """날짜 오름차순 (date, value) 목록."""

    points: list[tuple[date, float]] = field(default_factory=list)

    @property
    def last(self) -> tuple[date, float] | None:
        return self.points[-1] if self.points else None

    def value_ago(self, days: int) -> float | None:
        """마지막 관측일로부터 days 일 이전(또는 그 직전) 값."""
        if not self.points:
            return None
        cutoff = self.points[-1][0] - timedelta(days=days)
        prev = [v for d, v in self.points if d <= cutoff]
        return prev[-1] if prev else None


def new_http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers={"User-Agent": UA})


def _num(v: Any) -> float | None:
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if s in ("", ".", "NaN", "null"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


# ---- FRED -----------------------------------------------------------------
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"


def parse_fred_csv(text: str) -> Series:
    rows = list(csv.reader(io.StringIO(text)))
    pts: list[tuple[date, float]] = []
    for r in rows[1:]:
        if len(r) < 2:
            continue
        try:
            d = date.fromisoformat(r[0].strip())
        except ValueError:
            continue
        v = _num(r[1])
        if v is not None:
            pts.append((d, v))
    pts.sort()
    return Series(pts)


async def fetch_fred(http: httpx.AsyncClient, series_id: str, years: int = 3) -> Series:
    start = (date.today() - timedelta(days=365 * years)).isoformat()
    # FRED 는 직접 정한 User-Agent(앱 이름·브라우저 흉내 모두)에 응답하지 않고 연결을 붙잡아 두므로
    # FRED 요청만 httpx 기본 User-Agent 를 씁니다 (2026-12 확인).
    r = await http.get(FRED_CSV, params={"id": series_id, "cosd": start},
                       headers={"User-Agent": f"python-httpx/{httpx.__version__}"})
    r.raise_for_status()
    s = parse_fred_csv(r.text)
    if not s.points:
        raise ValueError(f"FRED {series_id}: 데이터 없음")
    return s


# ---- 한국은행 ECOS -----------------------------------------------------------
ECOS = "https://ecos.bok.or.kr/api/StatisticSearch"


def parse_ecos(d: dict) -> Series:
    if "RESULT" in d and "StatisticSearch" not in d:
        raise ValueError(f"ECOS: {d['RESULT'].get('MESSAGE', d['RESULT'])}")
    pts = []
    for row in d.get("StatisticSearch", {}).get("row", []):
        t, v = str(row.get("TIME", "")), _num(row.get("DATA_VALUE"))
        if v is None:
            continue
        try:
            if len(t) == 8:
                dt = date(int(t[:4]), int(t[4:6]), int(t[6:]))
            elif len(t) == 6:
                dt = date(int(t[:4]), int(t[4:6]), 1)
            else:
                continue
        except ValueError:
            continue
        pts.append((dt, v))
    pts.sort()
    return Series(pts)


async def fetch_ecos(http: httpx.AsyncClient, key: str, stat: str, cycle: str, item: str, months: int = 36) -> Series:
    end = date.today()
    start = end - timedelta(days=31 * months)
    fmt = "%Y%m" if cycle == "M" else "%Y%m%d"
    url = f"{ECOS}/{key}/json/kr/1/1000/{stat}/{cycle}/{start.strftime(fmt)}/{end.strftime(fmt)}/{item}"
    r = await http.get(url)
    r.raise_for_status()
    s = parse_ecos(r.json())
    if not s.points:
        raise ValueError(f"ECOS {stat}: 데이터 없음")
    return s


# ---- 일봉 (토스증권·업비트) -----------------------------------------------------
def _parse_day(ts: str) -> date | None:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(str(ts)[:10])
        except ValueError:
            return None


Bar = tuple  # (date, open, high, low, close)


def closes(bars: list[Bar]) -> Series:
    return Series([(b[0], b[4]) for b in bars])


def _bar(d: date | None, o: Any, h: Any, l: Any, c: Any) -> Bar | None:
    cv = _num(c)
    if d is None or cv is None:
        return None
    ov, hv, lv = _num(o), _num(h), _num(l)
    ov = cv if ov is None else ov
    hv = max(cv, ov) if hv is None else hv
    lv = min(cv, ov) if lv is None else lv
    return (d, ov, hv, lv, cv)


def _dedup(bars: list[Bar]) -> list[Bar]:
    by = {b[0]: b for b in bars}
    return [by[d] for d in sorted(by)]


def parse_toss_candles(result: Any) -> tuple[list[Bar], str | None, str | None]:
    """토스 응답(result)에서 일봉 목록, nextBefore, 통화."""
    if isinstance(result, dict):
        rows = result.get("candles") or result.get("items") or []
        nxt = result.get("nextBefore")
    else:
        rows, nxt = result or [], None
    bars, cur = [], None
    for c in rows:
        d = _parse_day(c.get("timestamp") or c.get("date") or "")
        b = _bar(d, c.get("openPrice"), c.get("highPrice"), c.get("lowPrice"), c.get("closePrice", c.get("close")))
        cur = cur or c.get("currency")
        if b:
            bars.append(b)
    return bars, nxt, (cur.get("code") if isinstance(cur, dict) else cur)


async def toss_daily(client, path: str, symbol: str | None, need: int = 270) -> tuple[list[Bar], str | None]:
    """토스증권 일봉. 한 번에 최대 200개라 nextBefore 로 이어 받습니다."""
    bars: list[Bar] = []
    before, cur = None, None
    for _ in range(3):
        params: dict[str, Any] = {"interval": "1d", "count": 200}
        if symbol:
            params["symbol"] = symbol
        if before:
            params["before"] = before
        got, before, c = parse_toss_candles(await client.request("GET", path, params=params))
        cur = cur or c
        bars += got
        if len(bars) >= need or not before or not got:
            break
    return _dedup(bars), cur


async def upbit_daily(http: httpx.AsyncClient, market: str, need: int = 380) -> list[Bar]:
    bars: list[Bar] = []
    to = None
    for _ in range(3):
        params: dict[str, Any] = {"market": market, "count": 200}
        if to:
            params["to"] = to
        r = await http.get("https://api.upbit.com/v1/candles/days", params=params)
        r.raise_for_status()
        rows = r.json()
        if not rows:
            break
        for c in rows:
            b = _bar(_parse_day(c.get("candle_date_time_kst", "")), c.get("opening_price"), c.get("high_price"),
                     c.get("low_price"), c.get("trade_price"))
            if b:
                bars.append(b)
        if len(bars) >= need:
            break
        to = rows[-1]["candle_date_time_utc"].replace("T", " ")
    return _dedup(bars)


# ---- RSS --------------------------------------------------------------------
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def _clean_text(s: str | None, limit: int = 220) -> str:
    t = _WS.sub(" ", _TAG.sub(" ", html.unescape(s or ""))).strip()
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def _safe_link(u: str | None) -> str | None:
    u = (u or "").strip()
    return u if u.startswith(("https://", "http://")) else None


def _date_of(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip()
    try:
        return parsedate_to_datetime(s).date().isoformat()
    except (TypeError, ValueError):
        pass
    m = re.match(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", s)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            return None
    return None


def _first(d: dict, *keys: str):
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


def parse_feed(xml_text: str | bytes, limit: int = 6) -> list[dict]:
    """RSS 2.0 / Atom 공통. 제목, 링크, 날짜, 짧은 요약만 추출."""
    if isinstance(xml_text, str):
        xml_text = xml_text.encode("utf-8")
    if b"<!ENTITY" in xml_text[:4000]:
        raise ValueError("허용하지 않는 XML 엔티티")
    root = ET.fromstring(xml_text)
    items = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        get = {c.tag.split("}")[-1]: c for c in el}
        link = get.get("link")
        href = None
        if link is not None:
            href = link.get("href") or (link.text or "")
        date_el = _first(get, "pubDate", "date", "published", "updated")
        desc_el = _first(get, "description", "summary")
        title = _clean_text(get["title"].text if "title" in get else "", 160)
        if not title:
            continue
        items.append({
            "title": title,
            "link": _safe_link(href),
            "date": _date_of(date_el.text if date_el is not None else None),
            "summary": _clean_text(desc_el.text if desc_el is not None else "") or None,
        })
    items.sort(key=lambda x: x["date"] or "", reverse=True)
    return items[:limit]


async def fetch_feed(http: httpx.AsyncClient, url: str, limit: int = 6) -> list[dict]:
    r = await http.get(url)
    r.raise_for_status()
    return parse_feed(r.content[:MAX_FEED_BYTES], limit)
