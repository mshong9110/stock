"""실행 중 설정을 바꿀 수 있는 런타임. 웹 UI 에서 키를 저장하면 연동을 다시 구성합니다."""

from __future__ import annotations

import asyncio
import time
from decimal import Decimal

from msa.assets.manual import ManualAssetIn, ManualAssetStore, ManualSource
from msa.assets.sources import StockBrokerSource
from msa.config import Settings
from msa.market.briefing import BriefingService
from msa.market.signals import SignalRulesStore
from msa.portfolio.service import PortfolioService, PortfolioView
from msa.portfolio.store import SnapshotStore
from msa.settings_store import SettingsStore

CACHE_SEC = 15  # 레이트리밋 보호: 이 시간 안의 재요청은 캐시로 응답


class PortfolioCache:
    def __init__(self, service: PortfolioService, store: SnapshotStore, listeners: list | None = None):
        self.service = service
        self.store = store
        self.listeners = listeners if listeners is not None else []  # 스냅샷 저장 후 호출 (예: 부채 기록)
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
                for fn in self.listeners:
                    try:
                        fn(self._view)
                    except Exception:  # noqa: BLE001 - 부가 기록 실패가 화면을 막지 않게
                        pass
            return self._view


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


class Runtime:
    def __init__(self, base: Settings, sources=None, usd_krw=None):
        self.base = base
        self.settings_store = SettingsStore(base.settings_path)
        self._fixed = (sources, usd_krw)  # 테스트용 주입
        self._lock = asyncio.Lock()
        self._closers: list = []
        self.settings: Settings = base
        self.sources: list = []
        self.stock_broker = None  # 시세 조회용 (토스 또는 모의)
        self.upbit_client = None
        self.mock_upbit = False
        self.view_listeners: list = []

    async def start(self) -> None:
        async with self._lock:
            self._build()

    async def rebuild(self) -> None:
        async with self._lock:
            await self._close()
            self._build()

    async def stop(self) -> None:
        async with self._lock:
            await self._close()

    async def _close(self) -> None:
        for c in self._closers:
            try:
                await c()
            except Exception:  # noqa: BLE001
                pass
        self._closers = []

    def _build(self) -> None:
        s = self.settings = self.settings_store.merged(self.base)
        self.manual = ManualAssetStore(s.db_path)
        self.snapshots = SnapshotStore(s.db_path)
        self.stock_broker = None
        self.upbit_client = None
        self.mock_upbit = False

        sources, fx = self._fixed
        if sources is None:
            sources = []
            if s.mock:
                from msa.broker.mock import MockBroker
                from msa.broker.upbit.source import MockUpbitSource

                self.stock_broker = MockBroker()
                toss = StockBrokerSource(self.stock_broker, name="toss")
                toss.label = "토스증권 (모의)"
                sources += [toss, MockUpbitSource()]
                self.mock_upbit = True
                _seed_demo_manual(self.manual)
            else:
                if s.toss_enabled:
                    from msa.gateway import build_gateway

                    gw = build_gateway(s)
                    self.stock_broker = gw.broker
                    sources.append(StockBrokerSource(gw.broker, name="toss"))
                    self._closers.append(gw.aclose)
                if s.upbit_enabled:
                    from msa.broker.upbit.client import UpbitClient
                    from msa.broker.upbit.source import UpbitSource

                    self.upbit_client = UpbitClient(s.upbit_access_key, s.upbit_secret_key.get_secret_value())
                    sources.append(UpbitSource(self.upbit_client))
                    self._closers.append(self.upbit_client.aclose)
            sources.append(ManualSource(self.manual))

            broker = self.stock_broker

            async def fx() -> Decimal | None:
                if broker is not None:
                    return await broker.get_usd_krw()
                return Decimal(str(s.usd_krw_fallback)) if s.usd_krw_fallback else None

        self.sources = sources
        self.signal_rules = SignalRulesStore(s.data_dir / "signal_rules.json")
        self.briefing = BriefingService(s, lambda: getattr(self.stock_broker, "client", None))
        self.cache = PortfolioCache(PortfolioService(sources, fx), self.snapshots, self.view_listeners)

    # ---- 시세 조회 -------------------------------------------------------
    async def quotes(self, symbols: list[str]) -> list[dict]:
        """국내 6자리 코드·미국 티커는 토스증권, 그 외 업비트 원화 마켓에 있는 심볼은 코인으로 조회."""
        out: list[dict] = []
        crypto, stocks = [], []
        known: set[str] = set()
        public_upbit = None
        if not self.mock_upbit:
            from msa.broker.upbit.client import UpbitClient

            public_upbit = self.upbit_client or UpbitClient("", "")
            try:
                known = {m["market"] for m in await public_upbit.get_markets()}
            except Exception:  # noqa: BLE001
                known = set()
        else:
            from msa.broker.upbit.source import MockUpbitSource

            known = {f"KRW-{f[0]}" for f in MockUpbitSource._FIXTURE}

        for sym in symbols:
            (crypto if f"KRW-{sym.upper()}" in known and not sym.isdigit() else stocks).append(sym)

        if stocks:
            if self.stock_broker is None:
                out += [{"symbol": x, "error": "토스증권이 연동되지 않았습니다"} for x in stocks]
            else:
                try:
                    for q in await self.stock_broker.get_quotes(stocks):
                        out.append({"symbol": q.symbol, "price": q.last_price, "currency": q.currency,
                                    "source": "토스증권", "error": None if q.last_price is not None else "시세 없음"})
                except Exception as e:  # noqa: BLE001
                    out += [{"symbol": x, "error": str(e)[:200]} for x in stocks]
        if crypto:
            if self.mock_upbit:
                from msa.broker.upbit.source import MockUpbitSource

                px = {f[0]: Decimal(f[3]) for f in MockUpbitSource._FIXTURE}
                out += [{"symbol": c.upper(), "price": px[c.upper()], "currency": "KRW", "source": "업비트 (모의)"} for c in crypto]
            else:
                try:
                    ts = await public_upbit.get_tickers([f"KRW-{c.upper()}" for c in crypto])
                    out += [{"symbol": t["market"][4:], "price": t["trade_price"], "currency": "KRW", "source": "업비트",
                             "change_rate": t.get("signed_change_rate")} for t in ts]
                except Exception as e:  # noqa: BLE001
                    out += [{"symbol": x, "error": str(e)[:200]} for x in crypto]
                finally:
                    if public_upbit is not self.upbit_client:
                        await public_upbit.aclose()
        elif public_upbit is not None and public_upbit is not self.upbit_client:
            await public_upbit.aclose()
        return out


# ---- 연결 테스트 ---------------------------------------------------------
async def test_toss(s: Settings) -> list[dict]:
    from msa.broker.toss.adapter import TossBroker
    from msa.broker.toss.client import TossClient

    steps: list[dict] = []
    if not s.toss_enabled:
        return [{"step": "키 확인", "ok": False, "detail": "Client ID 와 Client Secret 을 먼저 저장하세요."}]
    client = TossClient(s.toss_client_id, s.toss_client_secret.get_secret_value(), s.token_cache_path,
                        base_url=s.toss_base_url, account_seq=s.toss_account_seq)
    b = TossBroker(client)

    async def run(name, coro, fmt):
        try:
            r = await coro
            steps.append({"step": name, "ok": True, "detail": fmt(r)})
            return True
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "ip-not-allowed" in msg or "access_denied" in msg:
                msg += " → 토스증권 WTS > 설정 > Open API > 허용 IP 에 공인 IP 를 등록하세요."
            steps.append({"step": name, "ok": False, "detail": msg[:400]})
            return False

    try:
        if await run("토큰 발급", client.tokens.get(), lambda _: "성공"):
            if await run("계좌 조회", b.list_accounts(), lambda a: ", ".join(f"{x.seq} ({x.type})" for x in a) or "계좌 없음"):
                await run("시세 조회", b.get_quotes(["005930", "AAPL"]),
                          lambda qs: ", ".join(f"{q.symbol} {q.last_price}" for q in qs))
                await run("환율 조회", b.get_usd_krw(), lambda r: f"USD/KRW {r}")
    finally:
        await client.aclose()
    return steps


async def test_upbit(s: Settings) -> list[dict]:
    from msa.broker.upbit.client import UpbitClient

    if not s.upbit_enabled:
        return [{"step": "키 확인", "ok": False, "detail": "Access Key 와 Secret Key 를 먼저 저장하세요."}]
    c = UpbitClient(s.upbit_access_key, s.upbit_secret_key.get_secret_value())
    steps = []
    try:
        try:
            acc = await c.get_accounts()
            coins = [a["currency"] for a in acc if a["currency"] != "KRW"]
            steps.append({"step": "자산 조회", "ok": True, "detail": f"보유 {len(coins)}종: {', '.join(coins[:10]) or '-'}"})
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "no_authorization_ip" in msg:
                msg += " → 업비트 > 마이페이지 > Open API 관리 에서 허용 IP 를 등록하세요."
            if "out_of_scope" in msg:
                msg += " → 키에 '자산조회' 권한이 있는지 확인하세요."
            steps.append({"step": "자산 조회", "ok": False, "detail": msg[:400]})
        try:
            t = await c.get_tickers(["KRW-BTC"])
            steps.append({"step": "시세 조회", "ok": True, "detail": f"BTC {t[0]['trade_price']:,}원"})
        except Exception as e:  # noqa: BLE001
            steps.append({"step": "시세 조회", "ok": False, "detail": str(e)[:300]})
    finally:
        await c.aclose()
    return steps
