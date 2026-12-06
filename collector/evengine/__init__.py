"""뉴스·지표 중요도 엔진 (설계: docs/news-filter-design.md).

모듈
  common     경로·시각·설정
  calendar   예정 이벤트 일정 (FOMC 공식 일정, 규칙 추정 일정, 수집값에서 감지한 발표)
  intraday   분봉 수집 (Binance 5분봉, Yahoo 5분·1시간봉)
  prices     거래 세션과 가격 조회
  clusters   기사 → 이벤트 묶기 (도착 순서대로 한 건씩), 위키백과 당시 판 항목 읽기
  post       사후 반응 점수 R
  pre        사전 중요도 점수 P
  learn      워크포워드 학습, 기준선, 검증 지표
"""
