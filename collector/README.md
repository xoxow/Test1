# 매일 데이터 수집기

`collector/collect.py`가 무료·무키 공개 데이터를 받아 `data/`에 CSV와 JSONL로 쌓습니다.
`.github/workflows/collect-data.yml`이 매일 22:17 UTC(한국 07:17)에 자동 실행하고 결과를 커밋합니다.

| 구분 | 출처 | 저장 |
|---|---|---|
| 코인 일봉 | Binance 공개 시세 | `data/prices/crypto/` |
| 미국 주식·ETF·지수·환율·원자재 일봉 | Yahoo 차트 | `data/prices/{us,index,fx_commodity}/` (adj_close 포함) |
| 한국 주식 일봉 | 네이버 차트 | `data/prices/kr/` (최근 약 3000거래일) |
| 거시 지표 | FRED | `data/macro/`, `data/macro_vintages/` |
| 뉴스 목록 | GDELT | `data/news/YYYY/YYYY-MM-DD.jsonl` |

- 종목·지표·뉴스 주제는 `collector/config.json`에서 바꿉니다. 새 종목은 다음 실행 때 전체 과거를 받습니다.
- `macro_vintages`의 `seen_on`은 그 값이 처음 관측된 날입니다. 백테스트에서 `seen_on <= 매매일`인 값만 쓰면
  나중에 수정된 숫자를 미리 아는 실수(미래 정보 누출)를 막을 수 있습니다. 첫 수집분은 `initial`로 표시됩니다.
- 수동 실행: `python collector/collect.py` 또는 `--only prices,macro,news`
- 데이터는 개인 분석용입니다. 각 출처의 이용 약관을 따릅니다.
