"""시장 브리핑 조립: 지표 카드, ETF·코인 추세, 보고서 목록, 규칙 기반 요약.

요약 문장은 아래 규칙으로 자동 생성합니다(AI 아님). 투자 권유가 아니라 지표를 읽는 보조 자료입니다.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from msa.market import data as D
from msa.market.data import Series

CACHE_SEC = 30 * 60
CRYPTO = {"BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "AVAX", "LINK", "TRX", "DOT"}

FRED_SRC = ("FRED, 세인트루이스 연준", "https://fred.stlouisfed.org/series/")


@dataclass(frozen=True)
class Ind:
    key: str
    label: str
    group: str
    unit: str
    origin: str  # 원 작성 기관
    desc: str
    fred: str | None = None
    toss: str | None = None  # 토스 시장지표 심볼
    ecos: tuple[str, str, str] | None = None  # (통계표, 주기, 항목)
    yoy: bool = False
    digits: int = 2
    monthly: bool = False


INDICATORS: list[Ind] = [
    Ind("kr_base", "한국 기준금리", "한국", "%", "한국은행", "한국은행 금융통화위원회가 정하는 정책금리", ecos=("722Y001", "M", "0101000"), monthly=True),
    Ind("kospi", "코스피", "한국", "pt", "한국거래소", "국내 대표 주가지수", toss="KOSPI"),
    Ind("kosdaq", "코스닥", "한국", "pt", "한국거래소", "중소·성장주 중심 지수", toss="KOSDAQ"),
    Ind("kr3y", "국고채 3년", "한국", "%", "금융투자협회", "기준금리 기대를 반영하는 단기 시장금리", toss="KR_BOND_3Y", digits=3),
    Ind("kr10y", "국고채 10년", "한국", "%", "금융투자협회", "장기 성장·물가 기대를 반영", toss="KR_BOND_10Y", digits=3),
    Ind("usdkrw", "원/달러 환율", "한국", "원", "미 연준 H.10", "정오 뉴욕 기준 환율. 오르면 원화 약세", fred="DEXKOUS"),
    Ind("fedfunds", "미국 기준금리(실효)", "미국", "%", "뉴욕 연준", "연방기금 실효금리", fred="DFF"),
    Ind("us2y", "미 국채 2년", "미국", "%", "미 재무부", "향후 금리 경로 기대", fred="DGS2"),
    Ind("us10y", "미 국채 10년", "미국", "%", "미 재무부", "세계 자산가격의 기준 금리", fred="DGS10"),
    Ind("t10y2y", "장단기 금리차(10년-2년)", "미국", "%p", "세인트루이스 연준", "마이너스(역전)는 경기 둔화 신호로 자주 해석", fred="T10Y2Y"),
    Ind("us3m", "미 단기채 3개월", "미국", "%", "미 연준", "현금성 자산 수익률. 듀얼 모멘텀의 기준선", fred="DTB3"),
    Ind("cpi", "미국 소비자물가(전년비)", "미국", "%", "미 노동통계국", "연준 목표는 2% 안팎", fred="CPIAUCSL", yoy=True, monthly=True, digits=1),
    Ind("unrate", "미국 실업률", "미국", "%", "미 노동통계국", "경기 체력 지표", fred="UNRATE", monthly=True, digits=1),
    Ind("vix", "VIX 변동성 지수", "위험·원자재", "pt", "Cboe", "S&P500 옵션 기반 예상 변동성. 20 위면 불안, 30 위면 공포", fred="VIXCLS"),
    Ind("dxy", "달러 인덱스(광의)", "위험·원자재", "pt", "미 연준", "주요 교역국 대비 달러 가치", fred="DTWEXBGS"),
    Ind("wti", "WTI 유가", "위험·원자재", "$", "미 에너지정보청", "원유 가격. 물가에 영향", fred="DCOILWTICO"),
]

# (심볼, 이름) — 화면에서 바꿀 수 있습니다.
DEFAULT_WATCH = [
    ("SPY", "미국 S&P500"), ("QQQ", "미국 나스닥100"), ("EFA", "선진국(미국 제외)"), ("EEM", "신흥국"),
    ("IEF", "미 국채 7-10년"), ("GLD", "금"), ("069500", "KODEX 200"), ("229200", "KODEX 코스닥150"),
    ("148070", "국고채 10년 ETF"), ("132030", "KODEX 골드선물(H)"), ("BTC", "비트코인"), ("ETH", "이더리움"),
]
NAMES = dict(DEFAULT_WATCH)

FEEDS = [
    ("bok_press", "한국은행 보도자료", "https://www.bok.or.kr/portal/bbs/P0000559/news.rss?menuNo=200690"),
    ("bok_outlook", "한국은행 경제전망보고서", "https://www.bok.or.kr/portal/bbs/P0002359/news.rss?menuNo=200443"),
    ("bok_issue", "BOK 이슈노트", "https://www.bok.or.kr/portal/bbs/P0002353/news.rss?menuNo=200433"),
    ("bok_market", "한국은행 금융시장 동향", "https://www.bok.or.kr/portal/bbs/P0002017/news.rss?menuNo=200365"),
    ("fed_mp", "미 연준 통화정책 발표", "https://www.federalreserve.gov/feeds/press_monetary.xml"),
    ("fed_speech", "미 연준 연설", "https://www.federalreserve.gov/feeds/speeches.xml"),
    ("ecb_press", "유럽중앙은행 보도자료", "https://www.ecb.europa.eu/rss/press.xml"),
]

LINKS = [
    ("통화정책방향·의사록", "한국은행", "https://www.bok.or.kr", "기준금리 결정문과 금통위 의사록"),
    ("경제동향 (월간)", "KDI 한국개발연구원", "https://www.kdi.re.kr", "국책연구원의 월간 경기 판단"),
    ("최근 경제동향 (그린북)", "기획재정부", "https://www.moef.go.kr", "정부의 월간 경기 진단"),
    ("FOMC 일정·성명서", "미 연준", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", "금리 결정 일정, 성명서, 점도표"),
    ("베이지북", "미 연준", "https://www.federalreserve.gov/monetarypolicy/beige-book-default.htm", "12개 지역 연준의 경기 현장 보고"),
    ("세계경제전망 (WEO)", "IMF", "https://www.imf.org/en/Publications/WEO", "연 2회 세계 성장률 전망"),
    ("경제전망 (Economic Outlook)", "OECD", "https://www.oecd.org", "회원국 성장·물가 전망"),
]


def _yoy(s: Series) -> Series:
    pts = s.points
    by_month = {(d.year, d.month): v for d, v in pts}
    out = []
    for d, v in pts:
        prev = by_month.get((d.year - 1, d.month))
        if prev:
            out.append((d, (v / prev - 1) * 100))
    return Series(out)


def _ret(s: Series, days: int) -> float | None:
    if not s.points:
        return None
    old = s.value_ago(days)
    return None if not old else s.points[-1][1] / old - 1


def _spark(s: Series, n: int) -> list[float]:
    vals = [v for _, v in s.points[-n:]]
    if len(vals) > 90:  # 화면용으로 솎아내기
        step = len(vals) / 90
        vals = [vals[int(i * step)] for i in range(90)] + [vals[-1]]
    return [round(v, 4) for v in vals]


def indicator_view(ind: Ind, s: Series) -> dict:
    if ind.yoy:
        s = _yoy(s)
    last = s.last
    if not last:
        raise ValueError("데이터 없음")
    prev = s.value_ago(25 if ind.monthly else 30)
    src_url = (FRED_SRC[1] + ind.fred) if ind.fred else ("https://ecos.bok.or.kr" if ind.ecos else None)
    return {
        "key": ind.key, "label": ind.label, "group": ind.group, "unit": ind.unit, "digits": ind.digits,
        "value": round(last[1], 4), "as_of": last[0].isoformat(),
        "change": None if prev is None else round(last[1] - prev, 4),
        "change_basis": "전월 대비" if ind.monthly else "1개월 전 대비",
        "spark": _spark(s, 24 if ind.monthly else 130),
        "desc": ind.desc,
        "source": f"{ind.origin} · " + ("FRED" if ind.fred else "한국은행 ECOS" if ind.ecos else "토스증권"),
        "source_url": src_url,
    }


def trend_view(sym: str, s: Series, currency: str | None, source: str, crypto: bool) -> dict:
    last = s.last
    if not last:
        raise ValueError("데이터 없음")
    closes = [v for _, v in s.points]
    ma = sum(closes[-200:]) / 200 if len(closes) >= 200 else None
    return {
        "symbol": sym, "name": NAMES.get(sym, sym), "price": last[1], "as_of": last[0].isoformat(),
        "currency": currency or ("KRW" if crypto or sym.isdigit() else "USD"),
        "r1m": _ret(s, 30), "r3m": _ret(s, 91), "r12m": _ret(s, 365),
        "ma200": ma, "above_ma": None if ma is None else last[1] > ma,
        "dist_ma": None if ma is None else last[1] / ma - 1,
        "spark": _spark(s, 260), "source": source, "error": None,
    }


def dual_momentum(etfs: list[dict], tbill: float | None) -> dict | None:
    """Antonacci 듀얼 모멘텀(GEM) 규칙의 '이번 달 신호' 참고값. 주문하지 않습니다."""
    by = {e["symbol"]: e for e in etfs if not e.get("error")}
    us, intl, bond = by.get("SPY"), by.get("EFA"), by.get("IEF")
    if not us or not intl or us["r12m"] is None or intl["r12m"] is None or tbill is None:
        return None
    hurdle = tbill / 100
    best = us if us["r12m"] >= intl["r12m"] else intl
    if best["r12m"] > hurdle:
        pick, why = best, f"{best['name']} 12개월 수익률 {best['r12m']*100:.1f}% 가 더 높고 단기채({tbill:.2f}%)보다 높음"
    else:
        pick = bond or {"symbol": "채권", "name": "채권"}
        why = f"주식 12개월 수익률이 단기채({tbill:.2f}%)보다 낮아 채권으로 대피"
    return {"pick": pick["symbol"], "pick_name": pick["name"], "reason": why,
            "inputs": {"SPY": us["r12m"], "EFA": intl["r12m"], "tbill": hurdle}}


def make_summary(ind: dict[str, dict], etfs: list[dict]) -> list[dict]:
    out: list[dict] = []

    def add(tone: str, text: str):
        out.append({"tone": tone, "text": text})

    if (x := ind.get("t10y2y")):
        v = x["value"]
        if v < 0:
            add("bad", f"미 장단기 금리차 {v:+.2f}%p 로 역전 상태입니다. 과거 경기 둔화에 앞서 자주 나타난 신호입니다.")
        elif v < 0.5:
            add("mid", f"미 장단기 금리차 {v:+.2f}%p. 역전에서 벗어난 직후 구간으로, 정상화 과정에서 변동성이 커지기도 합니다.")
        else:
            add("good", f"미 장단기 금리차 {v:+.2f}%p 로 정상(우상향) 곡선입니다.")
    if (x := ind.get("vix")):
        v = x["value"]
        if v >= 30:
            add("bad", f"VIX {v:.1f}: 공포 구간입니다. 급락·급반등이 잦아 추세 신호의 헛신호가 늘어납니다.")
        elif v >= 20:
            add("mid", f"VIX {v:.1f}: 평소보다 불안한 시장입니다.")
        else:
            add("good", f"VIX {v:.1f}: 변동성이 낮은 평온한 시장입니다.")
    if (x := ind.get("fedfunds")) and x["change"] is not None:
        c = x["change"]
        word = "인하" if c <= -0.1 else "인상" if c >= 0.1 else "동결"
        add("mid", f"미국 기준금리(실효) {x['value']:.2f}%, 한 달 전보다 {c:+.2f}%p ({word} 흐름).")
    if (x := ind.get("kr_base")):
        add("mid", f"한국 기준금리 {x['value']:.2f}% ({x['as_of'][:7]} 기준).")
    if (x := ind.get("cpi")):
        v = x["value"]
        tone = "bad" if v >= 3 else "good" if v <= 2.5 else "mid"
        add(tone, f"미국 물가 상승률 {v:.1f}% (목표 2%). " + ("금리 인하 여력이 작습니다." if v >= 3 else "목표에 가까워지고 있습니다." if v <= 2.5 else "목표보다 다소 높습니다."))
    if (x := ind.get("usdkrw")) and x["change"] is not None:
        c = x["change"]
        add("mid", f"원/달러 {x['value']:,.0f}원, 한 달 새 {c:+,.0f}원 (" + ("원화 약세" if c > 0 else "원화 강세" if c < 0 else "보합") + "). 미국 자산의 원화 평가액에 영향을 줍니다.")
    trend = [e for e in etfs if not e.get("error") and e.get("above_ma") is not None]
    if trend:
        up = [e["name"] for e in trend if e["above_ma"]]
        dn = [e["name"] for e in trend if not e["above_ma"]]
        tone = "good" if len(up) > len(dn) else "bad" if len(dn) > len(up) else "mid"
        txt = f"200일 이동평균 기준 상승 추세 {len(up)}개, 하락 추세 {len(dn)}개."
        if dn:
            txt += " 하락 추세: " + ", ".join(dn[:5]) + ("…" if len(dn) > 5 else "") + "."
        add(tone, txt)
    return out


# ---- 수집 -------------------------------------------------------------------
class BriefingService:
    def __init__(self, settings, stock_client_getter: Callable[[], Any], http_factory=D.new_http):
        self.settings = settings
        self._toss = stock_client_getter
        self._http_factory = http_factory
        self._cache: dict | None = None
        self._at = 0.0
        self._lock = asyncio.Lock()
        self.bars: dict[str, tuple[list, str | None, str]] = {}  # 심볼 -> (일봉, 통화, 출처). 매매 신호 계산에 재사용

    def watchlist(self) -> list[str]:
        raw = (getattr(self.settings, "briefing_watchlist", "") or "").strip()
        if not raw:
            return [s for s, _ in DEFAULT_WATCH]
        syms = [x.strip().upper() for x in raw.replace(" ", ",").split(",") if x.strip()]
        return list(dict.fromkeys(syms))[:20]

    async def get(self, force: bool = False) -> dict:
        async with self._lock:
            if force or self._cache is None or time.monotonic() - self._at > CACHE_SEC:
                self.bars = {}
                self._cache = mock_briefing(self.watchlist(), self.bars) if self.settings.mock else await self._build()
                self._at = time.monotonic()
            return self._cache

    async def _build(self) -> dict:
        errors: list[str] = []
        toss = self._toss()
        ecos_key = self.settings.ecos_api_key.get_secret_value() if getattr(self.settings, "ecos_api_key", None) else ""
        async with self._http_factory() as http:

            async def one_ind(ind: Ind):
                if ind.fred:
                    return indicator_view(ind, await D.fetch_fred(http, ind.fred, years=3))
                if ind.toss:
                    if toss is None:
                        return None
                    bars, _ = await D.toss_daily(toss, f"/api/v1/market-indicators/{ind.toss}/candles", None, need=150)
                    return indicator_view(ind, D.closes(bars))
                if ind.ecos:
                    if not ecos_key:
                        return None
                    return indicator_view(ind, await D.fetch_ecos(http, ecos_key, *ind.ecos))
                return None

            async def one_etf(sym: str):
                crypto = sym in CRYPTO or sym.startswith("KRW-")
                try:
                    if crypto:
                        mk = sym if sym.startswith("KRW-") else f"KRW-{sym}"
                        bars = await D.upbit_daily(http, mk)
                        self.bars[sym.removeprefix("KRW-")] = (bars, "KRW", "업비트")
                        return trend_view(sym.removeprefix("KRW-"), D.closes(bars), "KRW", "업비트", True)
                    if toss is None:
                        return {"symbol": sym, "name": NAMES.get(sym, sym), "error": "토스증권 연동 필요"}
                    bars, cur = await D.toss_daily(toss, "/api/v1/candles", sym)
                    self.bars[sym] = (bars, cur, "토스증권")
                    return trend_view(sym, D.closes(bars), cur, "토스증권", False)
                except Exception as e:  # noqa: BLE001
                    return {"symbol": sym, "name": NAMES.get(sym, sym), "error": (str(e) or type(e).__name__)[:160]}

            async def one_feed(key, label, url):
                try:
                    return {"key": key, "label": label, "url": url, "items": await D.fetch_feed(http, url), "error": None}
                except Exception as e:  # noqa: BLE001
                    return {"key": key, "label": label, "url": url, "items": [], "error": (str(e) or type(e).__name__)[:160]}

            ind_res, etfs, reports = await asyncio.gather(
                asyncio.gather(*(one_ind(i) for i in INDICATORS), return_exceptions=True),
                asyncio.gather(*(one_etf(s) for s in self.watchlist())),
                asyncio.gather(*(one_feed(*f) for f in FEEDS)),
            )
        inds: dict[str, dict] = {}
        for ind, r in zip(INDICATORS, ind_res):
            if isinstance(r, Exception):
                errors.append(f"{ind.label}: {(str(r) or type(r).__name__)[:120]}")
            elif r:
                inds[ind.key] = r
        notes = []
        if toss is None:
            notes.append("토스증권을 연동하면 코스피·코스닥, 국고채 금리, 국내·미국 ETF 추세가 표시됩니다.")
        if not ecos_key:
            notes.append("한국은행 ECOS 인증키(무료)를 연동 설정에 넣으면 한국 기준금리가 표시됩니다.")
        return assemble(inds, list(etfs), list(reports), errors, notes, mock=False)


def assemble(inds: dict[str, dict], etfs: list[dict], reports: list[dict], errors: list[str], notes: list[str], mock: bool) -> dict:
    groups: dict[str, list] = {}
    for ind in INDICATORS:
        if ind.key in inds:
            groups.setdefault(ind.group, []).append(inds[ind.key])
    tbill = inds.get("us3m", {}).get("value")
    return {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "mock": mock,
        "summary": make_summary(inds, etfs),
        "indicators": [{"group": g, "items": items} for g, items in groups.items()],
        "etfs": etfs,
        "dual_momentum": dual_momentum(etfs, tbill),
        "reports": reports,
        "links": [{"label": a, "org": b, "url": c, "note": d} for a, b, c, d in LINKS],
        "errors": errors,
        "notes": notes,
    }


# ---- 모의 데이터 ------------------------------------------------------------------
def _synthetic(seed: int, start: float, drift: float, amp: float, n: int, step_days: int = 1) -> Series:
    """결정적(난수 없음) 예시 시계열: 완만한 추세 + 두 개의 파동."""
    today = date.today()
    pts = []
    for i in range(n):
        d = today - timedelta(days=(n - 1 - i) * step_days)
        v = start * (1 + drift) ** i + amp * (0.7 * math.sin(i / 23 + seed) + 0.3 * math.sin(i / 6.3 + seed * 2.1))
        pts.append((d, round(v, 4)))
    return Series(pts)


_MOCK_IND = {  # (시작값, 기간당 추세, 파동 진폭)
    "kr_base": (2.50, 0.0, 0.0), "kospi": (2500, 0.0006, 110), "kosdaq": (780, -0.0002, 35), "kr3y": (2.7, -0.0002, 0.12),
    "kr10y": (2.95, -0.0001, 0.12), "usdkrw": (1350, 0.0001, 22), "fedfunds": (4.3, -0.0003, 0.03), "us2y": (3.9, -0.0002, 0.18),
    "us10y": (4.2, 0.0, 0.16), "t10y2y": (0.3, 0.001, 0.15), "us3m": (4.2, -0.0003, 0.04), "cpi": (305, 0.0023, 0.4),
    "unrate": (4.0, 0.002, 0.08), "vix": (17, 0.0, 3.0), "dxy": (124, -0.0001, 1.5), "wti": (72, -0.0002, 4.0),
}
_MOCK_ETF = {
    "SPY": (520, 0.0007), "QQQ": (440, 0.0009), "EFA": (78, 0.0004), "EEM": (43, 0.0002), "IEF": (95, 0.0001),
    "GLD": (230, 0.0008), "069500": (34000, 0.0007), "229200": (11000, -0.0004), "148070": (110000, 0.0001),
    "132030": (15000, 0.0007), "BTC": (95_000_000, 0.0012), "ETH": (4_200_000, -0.0006),
}


def _noise(i: int, seed: int) -> float:
    """결정적 의사 난수 (-1~1)."""
    x = math.sin(i * 12.9898 + seed * 78.233) * 43758.5453
    return (x - math.floor(x)) * 2 - 1


def _mock_bars(s: Series, seed: int) -> list:
    out, prev = [], None
    for i, (d, c) in enumerate(s.points):
        o = prev if prev is not None else c
        spread = abs(c) * (0.006 + 0.004 * abs(math.sin(i * 0.9 + seed)))
        out.append((d, o, max(o, c) + spread, min(o, c) - spread, c))
        prev = c
    return out


def mock_briefing(watch: list[str], bars_out: dict | None = None) -> dict:
    inds = {}
    for i, ind in enumerate(INDICATORS):
        start, drift, vol = _MOCK_IND[ind.key]
        if ind.monthly:
            s = _synthetic(i, start, drift, vol, 40, step_days=30)
        else:
            s = _synthetic(i, start, drift, vol, 400)
        inds[ind.key] = indicator_view(ind, s)
    etfs = []
    for j, sym in enumerate(watch):
        start, drift = _MOCK_ETF.get(sym, (100, 0.0003))
        crypto = sym in CRYPTO
        s = _synthetic(j + 3, start, drift, start * (0.15 if crypto else 0.05), 400)
        # 지표 계산용 단기 파동 추가 (모의)
        s = Series([(d, v * (1 + (0.025 * math.sin(i / 2.7 + j) + 0.012 * _noise(i, j)) * (1.6 if crypto else 1)))
                    for i, (d, v) in enumerate(s.points)])
        if bars_out is not None:
            bars_out[sym] = (_mock_bars(s, j), "KRW" if crypto or sym.isdigit() else "USD", "모의 데이터")
        etfs.append(trend_view(sym, s, None, "모의 데이터", crypto))
    today = date.today().isoformat()
    reports = [
        {"key": k, "label": label, "url": url, "error": None,
         "items": [{"title": f"예시) {label} 최신 항목", "link": None, "date": today,
                    "summary": "모의 데이터 모드에서는 실제 피드 대신 예시를 보여줍니다. 실데이터 모드에서 원문 제목과 링크가 표시됩니다."}]}
        for k, label, url in FEEDS[:4]
    ]
    return assemble(inds, etfs, reports, [], ["모의 데이터입니다. 실제 시장 값이 아닙니다."], mock=True)
