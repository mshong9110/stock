"""명령줄 도구.

    msa check                 연결 점검 (토큰 발급, 계좌, 시세)
    msa quote 005930 AAPL     현재가
    msa holdings              보유 종목
    msa                       웹 UI 실행 + 브라우저 열기 (기본)
    msa serve [--mock]        웹 UI 실행 (http://127.0.0.1:8765)
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

import truststore

# 백신(Norton 등)의 HTTPS 검사 인증서처럼 OS 에만 등록된 루트 인증서도 신뢰하도록
# certifi 대신 OS 인증서 저장소를 씁니다.
truststore.inject_into_ssl()

from msa.broker.toss.errors import TossApiError  # noqa: E402
from msa.config import load_settings
from msa.gateway import build_gateway


def _fmt(v, nd=2) -> str:
    if v is None:
        return "-"
    return f"{v:,.{nd}f}"


async def cmd_check(gw) -> int:
    broker = gw.broker
    print("1) 토큰 발급 ...", end=" ")
    await broker.client.tokens.get()
    print("OK")
    print("2) 계좌 조회 ...", end=" ")
    accounts = await broker.list_accounts()
    print(f"OK ({len(accounts)}개: " + ", ".join(f"{a.seq}/{a.type}" for a in accounts) + ")")
    seq = await broker.ensure_account()
    print(f"   사용 계좌: {seq}")
    print("3) 시세 조회 (005930, AAPL) ...", end=" ")
    qs = await gw.get_quotes(["005930", "AAPL"])
    print("OK " + ", ".join(f"{q.symbol}={_fmt(q.last_price)} {q.currency or ''}" for q in qs))
    print(f"4) 실주문 스위치: {'켜짐' if gw.settings.trading_enabled else '꺼짐 (안전)'}")
    return 0


async def cmd_quote(gw, symbols: list[str]) -> int:
    for q in await gw.get_quotes(symbols):
        print(f"{q.symbol:<10} {_fmt(q.last_price):>14} {q.currency or ''}  {q.timestamp or ''}")
    return 0


async def cmd_holdings(gw) -> int:
    p = await gw.get_portfolio()
    print(f"{'종목':<10} {'이름':<16} {'수량':>10} {'평균가':>12} {'현재가':>12} {'평가금액':>14} {'수익률':>8}")
    for h in p.holdings:
        rate = f"{h.profit_rate * 100:.2f}%" if h.profit_rate is not None else "-"
        print(
            f"{h.symbol:<10} {h.name[:16]:<16} {_fmt(h.quantity, 4):>10} {_fmt(h.avg_price):>12} "
            f"{_fmt(h.last_price):>12} {_fmt(h.market_value, 0):>14} {rate:>8}"
        )
    usd = f", USD {_fmt(p.purchase_usd)}" if p.purchase_usd is not None else ""
    print(f"\n투자원금: KRW {_fmt(p.purchase_krw, 0)}{usd}")
    return 0


async def _run(args) -> int:
    settings = load_settings()
    gw = build_gateway(settings)
    try:
        if args.cmd == "check":
            return await cmd_check(gw)
        if args.cmd == "quote":
            return await cmd_quote(gw, args.symbols)
        if args.cmd == "holdings":
            return await cmd_holdings(gw)
        return 2
    except TossApiError as e:
        print(f"\n오류: {e}", file=sys.stderr)
        if e.status == 403:
            print("힌트: 토스증권 WTS > 설정 > Open API > 허용 IP 에 이 PC의 공인 IP를 등록했는지 확인하세요.", file=sys.stderr)
        return 1
    finally:
        await gw.aclose()


def cmd_serve(args) -> int:
    import threading
    import webbrowser

    import uvicorn

    from msa.web.app import create_app

    settings = load_settings()
    if getattr(args, "mock", False):
        settings.mock = True
    if settings.web_host not in ("127.0.0.1", "localhost"):
        print(f"경고: {settings.web_host} 로 열면 같은 네트워크의 다른 기기에서도 접속할 수 있습니다.", file=sys.stderr)
    url = f"http://127.0.0.1:{settings.web_port}" if settings.web_host in ("127.0.0.1", "localhost") else f"http://{settings.web_host}:{settings.web_port}"
    print(f"MS 자산 비서가 실행 중입니다: {url}")
    print("브라우저에서 연동 설정과 모든 조작을 할 수 있습니다. 종료하려면 이 창을 닫거나 Ctrl+C 를 누르세요.")
    if not getattr(args, "no_browser", False):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(settings), host=settings.web_host, port=settings.web_port, log_level="warning")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="msa", description="MS 주식 비서")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("check", help="연결 점검")
    q = sub.add_parser("quote", help="현재가 조회")
    q.add_argument("symbols", nargs="+")
    sub.add_parser("holdings", help="보유 종목 조회")
    sv = sub.add_parser("serve", help="localhost 웹 UI 실행")
    sv.add_argument("--mock", action="store_true", help="API 키 없이 모의 데이터로 실행")
    sv.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않음")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    try:
        if args.cmd in (None, "serve"):  # 인자 없이 실행하면 웹 UI
            return cmd_serve(args)
        return asyncio.run(_run(args))
    except RuntimeError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
