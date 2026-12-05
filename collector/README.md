# 매일 데이터 수집기

`collector/collect.py`가 무료·무키 공개 데이터를 받아 `data/`에 CSV와 JSONL로 쌓습니다.
`.github/workflows/collect-data.yml`이 매일 22:17 UTC(한국 07:17)에 자동 실행하고 결과를 커밋합니다.

| 구분 | 출처 | 저장 |
|---|---|---|
| 코인 일봉 | Binance 공개 시세 | `data/prices/crypto/` |
| 미국 주식·ETF·지수·환율·원자재 일봉 | Yahoo 차트 | `data/prices/{us,index,fx_commodity}/` (adj_close 포함) |
| 한국 주식 일봉 | 네이버 차트 | `data/prices/kr/` (최근 약 3000거래일) |
| 거시 지표 | FRED (접속 안 되면 미국 재무부 국채금리, BLS 물가·고용으로 대체) | `data/macro/`, `data/macro_vintages/` |
| 뉴스 목록 | GDELT | `data/news/YYYY/YYYY-MM-DD.jsonl` |

- 종목·지표·뉴스 주제는 `collector/config.json`에서 바꿉니다. 새 종목은 다음 실행 때 전체 과거를 받습니다.
- `macro_vintages`의 `seen_on`은 그 값이 처음 관측된 날입니다. 백테스트에서 `seen_on <= 매매일`인 값만 쓰면
  나중에 수정된 숫자를 미리 아는 실수(미래 정보 누출)를 막을 수 있습니다. 첫 수집분은 `initial`로 표시됩니다.
- 수동 실행: `python collector/collect.py` 또는 `--only prices,macro,news`
- 데이터는 개인 분석용입니다. 각 출처의 이용 약관을 따릅니다.

## FRED 키 (선택, 무료)
GitHub 서버에서는 키 없는 FRED 다운로드가 막혀 있어, 지금은 국채금리(DGS10, DGS2, T10Y2Y)와 물가·실업률·고용(CPIAUCSL, UNRATE, PAYEMS)만 대체 출처로 받습니다.
나머지 FRED 지표까지 받으려면:
1. fred.stlouisfed.org 에서 무료 계정을 만들고 API 키를 발급받습니다.
2. GitHub 저장소 Settings → Secrets and variables → Actions → New repository secret, 이름 `FRED_API_KEY`로 저장합니다.
키가 없으면 해당 지표는 실패가 아니라 "건너뜀"으로 기록됩니다.

## 분석 화면 (Backtest Lab)
- `python collector/build_lab.py` → 저장소 루트에 `lab.html` 생성 (데이터 포함 단일 파일, 더블클릭으로 열기)
- 매일 자동 실행 후 GitHub Actions 실행 페이지의 Artifacts 에서 `lab`(lab.html)을 내려받을 수도 있습니다 (14일 보관).
- 탭: 차트(지표, 아래 창에 RSI 또는 거시 지표), 종목 비교(수익률·상관계수), 백테스트(다음 날 시가 체결, 학습/검증 구간), 뉴스.
