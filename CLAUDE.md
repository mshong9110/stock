# CLAUDE.md

이 저장소에서 작업하는 Claude 를 위한 지침입니다. 사용자에게 보이는 답변과 화면 문구는 **한국어**로 씁니다.

## 프로젝트 목적

MS 자산 비서: 개인용 자산 관리 도구로, 세 단계로 만듭니다.

1. 전체 자산 포트폴리오 관리 (토스증권 국내·미국주식, 업비트 코인, 직접 입력한 부동산·현금·부채) — 완료, 계속 보강 중
2. 규칙 기반 자동매매 — 시장 브리핑·매매 신호(참고용)까지 있음, 주문 경로는 아직 닫혀 있음
3. AI 에이전트 / MCP 연동 주식 비서 — 조회 도구 레이어(`assistant/tools.py`)만 있음, MCP 서버는 다음 단계. 앱 안 Claude API 기능(채팅 탭, AI 추천 전략)은 사용자 요청으로 뺐습니다 (2026-12-25)

기능 설명은 `README.md` 에 있으니 기능을 바꾸면 README 도 함께 고칩니다.

## 구조

```
src/msa/
  config.py          .env 설정 (pydantic-settings)
  settings_store.py  화면에서 저장한 키 (var/settings.json, .env 보다 우선)
  gateway.py         브로커 단일 창구. 주문 차단은 여기서 강제
  cli.py             `msa` 명령 (serve, check, quote, holdings)
  broker/            토스(toss/), 업비트(upbit/, 조회 전용), 모의(mock.py)
  assets/            자산군 모델과 출처(토스·업비트·직접 입력)
  portfolio/         원화 환산 집계, 일별 SQLite 스냅샷
  wealth/            자산 추이, 리밸런싱, 부채, 현금흐름, 세금, 부동산 실거래가, 내 집 찾기(home.py), 근처 추천(nearby.py)
  market/            시장 브리핑(FRED·ECOS·RSS), 지표, 매매 신호
  sim/               투자 실험: 일봉 캐시(var/sim.sqlite3), 엔진, 전략, 지표, 모의투자 (가상 자금)
  assistant/         tools.py = 나중에 MCP 서버가 쓸 조회 전용 도구
  web/               FastAPI 앱, 라우트, static/ (바닐라 JS + CSS, ECharts, Pretendard 내장)
tests/               pytest (respx 로 HTTP 모킹, 실제 API 호출 없음)
```

## 실행과 테스트

```bash
pip install -e ".[dev]"
msa serve --mock     # 키 없이 모의 데이터로 웹 UI (http://127.0.0.1:8765)
msa                  # 실제 연동으로 실행
pytest               # 변경 후 반드시 통과 확인
```

Windows 사용자는 `start-windows.bat` 더블클릭으로 실행합니다 (`.venv` 자동 생성). Python 3.12 이상.
UI 를 바꾸면 `msa serve --mock` 으로 띄워 화면을 직접 확인합니다.

## 키와 환경 변수

- 키는 `.env` (예시는 `.env.example`) 또는 화면에서 저장한 `var/settings.json` 에 둡니다.
- `.env`, `var/` 는 절대 커밋하지 않습니다. 키·토큰 값을 출력하거나 로그·답변·커밋 메시지에 남기지 않습니다. 화면에는 끝 4자리만 보입니다.
- 새 설정을 추가하면 `config.py` 와 `.env.example` 을 함께 고칩니다 (값은 빈칸 또는 예시).

## 안전 규칙 (반드시 유지)

- `MSA_TRADING_ENABLED` 기본값은 `false` 이고 그대로 둡니다. 이 값을 켜거나, 화면에서 바꿀 수 있게 하거나, `.env.example` 기본값을 바꾸지 않습니다.
- 모든 주문은 `BrokerGateway.place_order` 를 통해서만 가며, 리스크 엔진(1회·일일 금액 한도, 손실 한도, 킬스위치)이 확정되기 전까지 실주문 경로를 열지 않습니다. 게이트웨이를 우회하는 주문 코드를 만들지 않습니다.
- 업비트는 조회 전용입니다. 주문 코드를 넣지 않습니다.
- 주문(POST)은 5xx 에서 자동 재시도하지 않습니다 (중복 주문 방지).
- 투자 실험(`sim/`)은 가상 자금 계산만 합니다. 게이트웨이·주문 함수를 import 하지 않습니다 (`tests/test_sim.py` 가 확인).
- 실험 엔진은 결정일 종가까지의 데이터만 전략에 넘기고 다음 거래일 시가로 체결합니다. 미래 데이터를 쓰는 전략·지표를 만들지 않습니다. 전략 규칙을 바꾸면 `Strategy.version` 을 올립니다 (모의투자 화면에 표시됨).
- 지표는 `Panel.ind` 에서 종목의 거래일 기준으로 계산하며, 그날까지의 값만 씁니다 (`hh`/`ll` 은 오늘 제외). 새 지표를 넣으면 `test_indicators_do_not_use_future_bars` 에 추가합니다.
- 수식 전략(`sim/formula.py`)의 계수는 시험 연도 1월 1일 전 데이터로만 맞춥니다 (워크포워드). 화면에는 사후 적합과 워크포워드를 항상 나란히 보여 줍니다. 방정식·탐색 규칙을 바꾸면 `formula.VERSION` 을 올립니다 (저장된 계수를 다시 맞춤).
- MCP 도구는 조회 전용입니다. 주문·설정 변경·자산 수정 도구를 추가하지 않습니다.
- 근처 아파트 추천(`wealth/nearby.py`)의 위치 검색은 OpenStreetMap Nominatim 사용 정책(1초 1건, 결과 캐시)을 지킵니다. 요청에 사용자 이메일 등 개인 정보를 넣지 않습니다.
- 매매 신호와 요약은 참고용이며, 화면 문구에 투자 권유처럼 쓰지 않습니다. 세금은 추정치로 표시합니다.

## UI 원칙

화면 작업은 `.claude/skills/unslop` 스킬(`/unslop`) 기준을 따릅니다.

- 무채색 그래파이트 표면 + 놋쇠색 포인트 하나. 색은 차트와 자산 구성 막대에만
- 발광, 색 그라데이션, 그라데이션 글자, 이모지 라벨 금지
- 숫자는 고정폭, 단위는 흐리게, 간격은 4px 단위. 공통 토큰은 `web/static/theme.css`
- 문구는 짧고 자연스러운 한국어, 버튼으로 조작 가능하게 (사용자는 명령어 없이 씁니다)

## 작업 흐름 (초안 단계 규칙)

- 클라우드 세션: 완성된 작업은 사용자 확인을 기다리지 않고 바로 `main` 에 합칩니다 (`pytest` 통과 후). 합친 뒤 PC 폴더 `C:\Users\hong\Desktop\code\stock` 에도 반영합니다 (`git pull`). PC 가 꺼져 있거나 연결되지 않으면 반영하지 못했다고 분명히 알립니다.
- 로컬 세션 (PC 의 `C:\Users\hong\Desktop\code\stock` 에서 직접 작업할 때): `pytest` 통과 후 커밋·푸시하기 전에 사용자에게 먼저 묻습니다.
- 커밋 메시지는 한국어로 무엇을 바꿨는지 한 줄 요약합니다.
- 실주문 차단과 리스크 한도 규칙은 이 흐름에서도 예외 없이 유지합니다.
