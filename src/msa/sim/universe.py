"""실험 대상 종목.

개별 주식 대신 ETF 만 씁니다. 오늘 살아남은 개별 종목으로 과거를 시험하면 결과가 부풀려지기
(생존 편향) 때문입니다. 상장일 이전에는 데이터가 없으므로 그 종목은 자동으로 후보에서 빠집니다.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Asset:
    symbol: str
    name: str
    market: str  # KR | US
    kind: str  # equity | bond | gold

    @property
    def currency(self) -> str:
        return "USD" if self.market == "US" else "KRW"


ASSETS: list[Asset] = [
    # 국내 (토스증권 일봉: 2006~2018 년 상장)
    Asset("069500", "KODEX 200", "KR", "equity"),
    Asset("229200", "KODEX 코스닥150", "KR", "equity"),
    Asset("091160", "KODEX 반도체", "KR", "equity"),
    Asset("091170", "KODEX 은행", "KR", "equity"),
    Asset("091180", "KODEX 자동차", "KR", "equity"),
    Asset("102970", "KODEX 증권", "KR", "equity"),
    Asset("117460", "KODEX 에너지화학", "KR", "equity"),
    Asset("266420", "KODEX 헬스케어", "KR", "equity"),
    Asset("139260", "TIGER 200 IT", "KR", "equity"),
    Asset("305720", "KODEX 2차전지산업", "KR", "equity"),
    Asset("114260", "KODEX 국고채3년", "KR", "bond"),
    Asset("132030", "KODEX 골드선물(H)", "KR", "gold"),
    # 미국
    Asset("SPY", "S&P 500", "US", "equity"),
    Asset("QQQ", "나스닥 100", "US", "equity"),
    Asset("IWM", "러셀 2000 (소형주)", "US", "equity"),
    Asset("EFA", "선진국 (미국 제외)", "US", "equity"),
    Asset("EEM", "신흥국", "US", "equity"),
    Asset("XLK", "미국 기술", "US", "equity"),
    Asset("XLF", "미국 금융", "US", "equity"),
    Asset("XLE", "미국 에너지", "US", "equity"),
    Asset("XLV", "미국 헬스케어", "US", "equity"),
    Asset("XLY", "미국 경기소비재", "US", "equity"),
    Asset("XLP", "미국 필수소비재", "US", "equity"),
    Asset("XLI", "미국 산업재", "US", "equity"),
    Asset("XLU", "미국 유틸리티", "US", "equity"),
    Asset("XLB", "미국 소재", "US", "equity"),
    Asset("SMH", "미국 반도체", "US", "equity"),
    Asset("SCHD", "미국 배당성장", "US", "equity"),
    Asset("VNQ", "미국 리츠", "US", "equity"),
    Asset("IEF", "미 국채 7-10년", "US", "bond"),
    Asset("TLT", "미 국채 20년+", "US", "bond"),
    Asset("GLD", "금", "US", "gold"),
]
BY_SYMBOL: dict[str, Asset] = {a.symbol: a for a in ASSETS}

BENCH_US = "SPY"  # 미국 대표: S&P 500
BENCH_KR = "069500"  # 국내 대표: KODEX 200
SAFE_US = "IEF"
SAFE_KR = "114260"
FX = "USDKRW"  # 캐시 안의 원/달러 환율 시계열 이름


def name_of(sym: str) -> str:
    a = BY_SYMBOL.get(sym)
    return a.name if a else sym
