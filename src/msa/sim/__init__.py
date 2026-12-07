"""가상 자금 투자 실험실 (주문하지 않음).

- universe.py   실험에 쓰는 종목(ETF) 목록, 벤치마크, 방어 자산
- prices.py     과거 일봉 캐시 (SQLite) 와 갱신 작업 (토스증권 일봉 + FRED 원/달러 환율)
- engine.py     가상 계좌 계산: 결정은 그날 종가까지의 정보로, 체결은 다음 거래일 시가
- strategies.py 비교할 투자 방법들
- metrics.py    성과 지표
- service.py    백테스트 · 모의투자(오늘부터 가상 계좌) 묶음

이 모듈은 브로커 주문 창구(BrokerGateway)를 전혀 쓰지 않습니다. 시세 조회만 합니다.
"""
