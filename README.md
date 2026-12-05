# MS 자산 비서

주식(토스증권), 코인(업비트), 부동산·예금 등 직접 입력 자산을 한 화면에서 관리하는 개인용 도구입니다. 세 가지 구성요소를 단계적으로 만듭니다.

1. 전체 자산 포트폴리오 관리 (국내주식, 미국주식, 코인, 부동산, 현금, 기타)
2. 규칙 기반 자동매매
3. AI 에이전트 / MCP 연동 주식 비서

설계 문서: [토스증권 기반 주식 비서 설계안](https://claude.ai/artifact/LpD8ut6SFTUj1wEwoVxdaf)

## 진행 상황

- 0단계 (기반): 완료
- 1단계 (전체 자산 포트폴리오 웹 UI): 이 브랜치

## 포트폴리오 웹 UI

```bash
msa serve --mock     # API 키 없이 모의 데이터로 화면 확인 (별도 DB: var/msa-mock.sqlite3)
msa serve            # .env 에 넣은 연동만 켜짐. 키가 하나도 없으면 직접 입력 자산만 표시
```

연동 출처

| 출처 | 자산군 | 필요한 설정 |
| --- | --- | --- |
| 토스증권 | 국내주식, 미국주식 | `TOSS_CLIENT_ID`, `TOSS_CLIENT_SECRET`, 허용 IP |
| 업비트 | 코인, 원화 예수금 | `UPBIT_ACCESS_KEY`, `UPBIT_SECRET_KEY` ("자산조회" 권한만), 허용 IP |
| 직접 입력 | 부동산, 현금, 기타 등 | 없음 (화면 하단에서 추가·수정) |

한 출처가 실패해도 나머지는 표시되고, 실패한 출처는 상단에 빨간 점과 경고로 알려 줍니다.

브라우저에서 http://127.0.0.1:8765 를 엽니다. 기본값은 이 PC에서만 접속되는 127.0.0.1 입니다.

- 총자산·손익 (달러 자산은 토스증권 USD/KRW 매매기준율, 토스 미연동 시 `MSA_USD_KRW` 로 환산)
- 자산군 비중, 출처별 합계, 보유 자산 표 (정렬, 자산군 필터, 비중 막대)
- 직접 입력 자산 추가·수정·삭제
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
- 리스크 엔진(1회·일일 한도, 손실 한도, 킬스위치)이 들어오는 3~4단계 전까지 실주문 경로는 열지 않습니다. 업비트 연동은 조회 전용이며 주문 코드가 없습니다.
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
  assets/                 자산군 모델, 출처(토스·업비트·직접 입력)
  portfolio/              원화 환산 집계, 일별 스냅샷
  web/                    localhost 대시보드
  gateway.py              브로커 게이트웨이 (주문 차단)
  cli.py                  명령줄 도구
  broker/
    base.py               브로커 어댑터 인터페이스
    models.py             브로커 중립 도메인 모델
    upbit/
      client.py           업비트 클라이언트 (JWT HS256, 조회 전용)
      source.py           업비트 잔고 → 자산
    toss/
      client.py           HTTP 클라이언트 (재시도, 오류 파싱)
      token.py            토큰 단일 관리
      ratelimit.py        그룹별 초당 한도
      adapter.py          토스 응답 → 도메인 모델
```
