# MS 주식 비서

토스증권 Open API 기반 개인용 주식 도구입니다. 세 가지 구성요소를 단계적으로 만듭니다.

1. 포트폴리오 관리 (국내 + 미국)
2. 규칙 기반 자동매매
3. AI 에이전트 / MCP 연동 주식 비서

설계 문서: [토스증권 기반 주식 비서 설계안](https://claude.ai/artifact/LpD8ut6SFTUj1wEwoVxdaf)

## 진행 상황

- 0단계 (기반): 완료
- 1단계 (포트폴리오 웹 UI): 이 브랜치

## 포트폴리오 웹 UI

```bash
msa serve --mock     # API 키 없이 모의 데이터로 화면 확인
msa serve            # 토스증권 실계좌 (.env 필요)
```

브라우저에서 http://127.0.0.1:8765 를 엽니다. 기본값은 이 PC에서만 접속되는 127.0.0.1 입니다.

- 총 평가금액·손익 (미국 종목은 토스증권 USD/KRW 매매기준율로 원화 환산)
- 국내/미국 비중, 보유 종목 표 (정렬, 국내/미국 필터, 비중 막대)
- 평가금액 추이: 조회할 때마다 그날의 스냅샷을 SQLite(`var/msa.sqlite3`)에 저장
- 60초마다 자동 갱신, 서버는 15초 캐시로 레이트리밋 보호
- 실주문 상태 배지 (기본 꺼짐)

참고: 미국 종목의 원화 투자원금은 매수 시점이 아닌 현재 환율로 환산한 근사치입니다.

## 0단계 (기반)

- 토스증권 API 클라이언트: OAuth2 토큰 단일 관리(파일 캐시 + 잠금), API 그룹별 레이트리밋, 재시도
- 브로커 어댑터 인터페이스 (나중에 KIS 등 추가 가능)
- 브로커 게이트웨이: 모든 접근의 단일 창구, **실주문은 기본 차단**
- CLI: 연결 점검, 시세, 보유 종목

## 준비

1. 토스증권 WTS > 설정 > Open API 에서 `client_id`, `client_secret` 발급
2. 같은 화면의 **허용 IP** 에 이 프로그램을 실행할 PC/서버의 공인 IP 등록
3. 설치

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e '.[dev]'
cp .env.example .env   # 값 채우기
```

## 사용

```bash
msa check                  # 토큰 발급 → 계좌 → 시세 순서로 점검
msa quote 005930 AAPL      # 현재가 (국내 6자리 코드, 미국 티커)
msa holdings               # 보유 종목과 수익률
```

## 안전장치

- `MSA_TRADING_ENABLED=false` 가 기본값이며, 이 상태에서는 게이트웨이가 모든 주문을 거부합니다.
- 리스크 엔진(1회·일일 한도, 손실 한도, 킬스위치)이 들어오는 3~4단계 전까지 실주문 경로는 열지 않습니다.
- 주문(POST)은 5xx 에서 자동 재시도하지 않습니다(중복 주문 방지).
- 토큰은 `var/toss_token.json` (권한 600)에 캐시되며 `.gitignore` 대상입니다.

## 테스트

```bash
pytest
```

## 구조

```
src/msa/
  config.py               환경 변수 설정
  gateway.py              브로커 게이트웨이 (주문 차단)
  cli.py                  명령줄 도구
  broker/
    base.py               브로커 어댑터 인터페이스
    models.py             브로커 중립 도메인 모델
    toss/
      client.py           HTTP 클라이언트 (재시도, 오류 파싱)
      token.py            토큰 단일 관리
      ratelimit.py        그룹별 초당 한도
      adapter.py          토스 응답 → 도메인 모델
```
